"""Recording diagnostics; describe timing, never infer a score for singing quality."""
from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np

from .audio import validate_audio, dbfs
from .timeline import number, read_json, write_json


def capture_metadata(data, reference_seconds, has_accompaniment):
    """Validate measured browser clock metadata; no trusted sample-clock claim."""
    if not isinstance(data, dict):
        raise ValueError("Recording metadata must be an object")
    mode = data.get("mode")
    if mode not in {"reference", "accompaniment"} or (mode == "accompaniment" and not has_accompaniment):
        raise ValueError("Unknown playback track")
    bounds = {"reference_offset_seconds":(-2, 15), "reference_played_seconds":(0, reference_seconds+2),
              "elapsed_seconds":(.05, 905), "latency_correction_ms":(-1000,1000)}
    result = {"mode":mode}
    for key,(lo,hi) in bounds.items():
        value=data.get(key)
        if not number(value) or not lo <= value <= hi:
            raise ValueError(f"Invalid recording metadata: {key}")
        result[key]=float(value)
    settings=data.get("capture_settings", {})
    if isinstance(settings,dict):
        result["capture_settings"]={k: v for k,v in settings.items()
                                    if k in {"echoCancellation","noiseSuppression","autoGainControl"} and type(v) is bool}
    return result


def active_segments(x, sample_rate):
    """Conservative energy-based activity estimates, not verified vocal words."""
    x=validate_audio(x)
    hop=max(1,round(sample_rate*.02))
    n=len(x)//hop
    if not n:
        return [], -50.
    levels=20*np.log10(np.maximum(
        np.sqrt(np.mean(np.square(x[:n*hop].reshape(n,hop,2),dtype=np.float64),axis=(1,2))),1e-20))
    high=float(np.percentile(levels,90))
    # Recording levels vary; be conservative near a noisy floor.
    threshold=max(-55.,min(-28.,high-24))
    if high < -60:
        return [], threshold
    edges=np.flatnonzero(np.diff(np.pad((levels>threshold).astype(np.int8),(1,1))))
    runs=[]
    for a,b in zip(edges[::2],edges[1::2]):
        if runs and (a-runs[-1][1])*hop/sample_rate < .28:
            runs[-1]=(runs[-1][0],int(b))
        else:
            runs.append((int(a),int(b)))
    return [(a*hop/sample_rate,b*hop/sample_rate) for a,b in runs if (b-a)*hop/sample_rate>=.15],threshold


def phase_feedback(candidates, reference, metadata, *, method, evidence=None):
    """Compare onset candidates on the same estimated playback clock."""
    if len(candidates)!=len(reference):
        raise ValueError("Unequal phrase counts")
    offset=metadata["reference_offset_seconds"]+metadata["latency_correction_ms"]/1000
    rows=[]
    for i,((start,end),cue) in enumerate(zip(candidates,reference),1):
        error=start-offset-cue["start"]
        row={"source_groups":cue["source_groups"],"reference_start":cue["start"],
             "recorded_start":start,"recorded_end":end,"recorded_relative_to_reference_seconds":start-offset,
             "estimated_delay_seconds":error}
        if "end" in cue:
            row["duration_difference_seconds"]=(end-start)-(cue["end"]-cue["start"])
        if evidence is not None:
            row["evidence"]=evidence[i-1]
        rows.append(row)
    return {"method":method,"provisional":True,
            "mean_absolute_onset_error_seconds":float(np.mean([abs(r["estimated_delay_seconds"]) for r in rows])),
            "phrases":rows}


def basic_feedback(x,sample_rate,reference_seconds,reference_cues,metadata):
    """Immediate diagnostics even without a language model."""
    x=validate_audio(x)
    seconds=len(x)/sample_rate
    segments,threshold=active_segments(x,sample_rate)
    offset=metadata["reference_offset_seconds"]+metadata["latency_correction_ms"]/1000
    complete=metadata["reference_played_seconds"]>=reference_seconds-.3
    peak=float(np.max(abs(x)))
    activity=sum(b-a for a,b in segments)
    info={
        "duration_seconds":seconds,"reference_duration_seconds":reference_seconds,
        "duration_difference_seconds":seconds-offset-reference_seconds,
        "playback_complete":complete,"playback_seconds":metadata["reference_played_seconds"],
        "rms_dbfs":dbfs(x),"sample_peak_dbfs":20*math.log10(max(peak,1e-20)),
        "near_full_scale_fraction":float(np.mean(abs(x)>=.99)),
        "activity_seconds":activity,"estimated_quiet_seconds":max(0,seconds-activity),
        "activity_sections":len(segments),"reference_groups":len(reference_cues),
        "activity_threshold_dbfs":threshold,"activity_segments":[{"start":a,"end":b} for a,b in segments],
        "timing_note":"Browser playback and microphone clocks are estimated; device latency and noise can affect timing.",
        "phase_feedback":None
    }
    notes=[]
    if not complete:
        notes.append("Reference playback did not finish. Full-song phrase comparison is unavailable for this attempt.")
    if not segments:
        notes.append("No clear sound activity detected. Check the microphone and recording level.")
    if info["rms_dbfs"] < -40:
        notes.append("Recording level is low. Check the microphone or input gain before another take.")
    if info["near_full_scale_fraction"]>.001:
        notes.append("Some samples are near full scale; lower microphone input gain if the recording sounds distorted.")
    if segments:
        info["first_activity_relative_to_reference_seconds"]=segments[0][0]-offset
        info["last_activity_relative_to_reference_seconds"]=segments[-1][1]-offset
    if complete and len(segments)==len(reference_cues):
        info["phase_feedback"]=phase_feedback(segments,reference_cues,metadata,
               method="Pause-based candidate: matching section count only; lyric identity is not verified.")
        notes.append("Section count matches the reference groups. Timing estimates assume the same lyric order.")
    elif complete and segments:
        notes.append(f"Detected {len(segments)} sound sections for {len(reference_cues)} reference groups. Not enough evidence to assign lyrics by sequence alone.")
    info["notes"]=notes
    return info


def forced_feedback(result,reference,metadata):
    """Aggregate individual CTC candidates to the reference grouping."""
    expected=[j for row in reference for j in row["source_groups"]]
    by_group={c["source_groups"][0]:c for c in result["cues"] if len(c["source_groups"])==1}
    diag={d["source_group"]:d for d in result["ctc_diagnostics"]}
    if set(by_group)!=set(expected) or set(diag)!=set(expected):
        raise ValueError("Forced alignment did not cover the reference lyrics")
    candidates=[];evidence=[]
    for row in reference:
        ids=row["source_groups"]
        candidates.append((by_group[ids[0]]["start"],by_group[ids[-1]]["end"]))
        evidence.append({"min_geometric_token_probability":min(diag[i]["geometric_mean_token_probability"] for i in ids),
                         "max_fraction_tokens_below_0_1":max(diag[i]["fraction_tokens_below_0_1"] for i in ids),
                         "low_evidence":any(diag[i]["fraction_tokens_below_0_1"]>.5 or diag[i]["geometric_mean_token_probability"]<.1 for i in ids)})
    return phase_feedback(candidates,reference,metadata,
           method="Experimental Punjabi character-CTC; forced transcript, uncalibrated evidence, review against audio.",
           evidence=evidence)


def main():
    # Internal worker; server may invoke through the Linux offline launcher.
    p=argparse.ArgumentParser()
    p.add_argument("audio",type=Path)
    p.add_argument("groups",type=Path)
    p.add_argument("model_dir",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--tempo",type=float,default=1.0)
    a=p.parse_args()
    import onnxruntime as ort
    ort.disable_telemetry_events()
    from .ctc import align_recording
    result=align_recording(a.audio,read_json(a.groups),a.model_dir,analysis_tempo=a.tempo)
    write_json(a.output,result)

if __name__=="__main__":main()
