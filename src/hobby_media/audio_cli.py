"""HobbyMedia audio-only tools: separate, compare, trim-pauses and mix."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

from .audio import (SAMPLE_RATE, apply_pauses, check_binding, compare_starts, dbfs,
                    decode, mix_tracks, plan_pauses, reserve_outputs, validate_timing, write_audio)
from .timeline import read_json, sha256_file, write_json


def paired_inputs(args):
    audio, ref = decode(args.vocal), decode(args.reference_audio)
    timing, rt = read_json(args.vocal_timeline), read_json(args.reference_timeline)
    check_binding(timing,args.vocal,len(audio)/SAMPLE_RATE)
    check_binding(rt,args.reference_audio,len(ref)/SAMPLE_RATE)
    cues = validate_timing(timing,len(audio)/SAMPLE_RATE,ends=True)
    rc = validate_timing(rt,len(ref)/SAMPLE_RATE,ends=False)
    compare_starts(cues,rc)
    return audio,ref,timing,cues,rc


def timing_args(p):
    p.add_argument("vocal",type=Path)
    p.add_argument("vocal_timeline",type=Path)
    p.add_argument("reference_audio",type=Path,help="Audio used for reference timings (e.g. original mix)")
    p.add_argument("reference_timeline",type=Path,help="Source-bound onset cues from reference alignment")
    p.add_argument("--report",type=Path,required=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command",required=True)
    sep = sub.add_parser("separate", help="Extract accompaniment with a local, verified ONNX model")
    sep.add_argument("audio",type=Path)
    sep.add_argument("--model",type=Path,required=True)
    sep.add_argument("--accompaniment",type=Path,required=True)
    sep.add_argument("--vocals",type=Path,required=True)
    sep.add_argument("--threads",type=int,default=2)
    sep.add_argument("--report",type=Path,required=True)
    compare = sub.add_parser("compare",help="Compare onset errors, durations and RMS levels")
    timing_args(compare)
    trim = sub.add_parser("trim-pauses",help="Remove quiet gaps only, preserve sung samples")
    timing_args(trim)
    trim.add_argument("--output",type=Path,required=True)
    trim.add_argument("--output-timeline",type=Path,required=True)
    trim.add_argument("--threshold-dbfs",type=float,default=-50)
    trim.add_argument("--min-gap",type=float,default=.25)
    trim.add_argument("--guard",type=float,default=.08)
    mix = sub.add_parser("mix",help="Mix without pitch changes, stretching or truncation")
    mix.add_argument("vocal",type=Path)
    mix.add_argument("accompaniment",type=Path)
    mix.add_argument("--output",type=Path,required=True)
    mix.add_argument("--preview",type=Path,help="Optional MP3 listening copy")
    mix.add_argument("--report",type=Path,required=True)
    mix.add_argument("--relative-db",type=float,default=-6.,help="Backing RMS relative to vocal")
    mix.add_argument("--backing-offset",type=float,default=0.,help="Fixed seconds, positive delays backing")
    levels = mix.add_mutually_exclusive_group()
    levels.add_argument("--target-rms-dbfs",type=float,help="Common peak-constrained output RMS")
    levels.add_argument("--match-reference-level",type=Path,help="Match RMS of a supplied full mix if headroom permits")
    mix.add_argument("--ceiling-dbfs",type=float,default=-1.)
    a = p.parse_args(argv)
    if a.command == "separate":
        from .separation import separate_model, MODEL_NAME, MODEL_SHA256
        reserve_outputs([a.accompaniment,a.vocals,a.report],[a.audio,a.model])
        x = decode(a.audio)
        backing,vocal = separate_model(x,a.model,threads=a.threads,
                                      progress=lambda i,n: print(f"Separation chunk {i}/{n}",flush=True))
        write_audio(a.accompaniment,backing)
        write_audio(a.vocals,vocal)
        report = {"audio_sha256":sha256_file(a.audio),"model":MODEL_NAME,"model_sha256":MODEL_SHA256,
                  "duration_seconds":len(x)/SAMPLE_RATE,"input_rms_dbfs":dbfs(x),
                  "accompaniment_rms_dbfs":dbfs(backing),"vocals_rms_dbfs":dbfs(vocal),
                  "note":"Estimated stems; listen for residual vocals and missing instruments."}
    elif a.command in {"compare","trim-pauses"}:
        inputs = [a.vocal,a.reference_audio,a.vocal_timeline,a.reference_timeline]
        outputs = [a.report] + ([a.output,a.output_timeline] if a.command=="trim-pauses" else [])
        reserve_outputs(outputs,inputs)
        x,ref,timing,cues,rc = paired_inputs(a)
        report = {"vocal_audio_sha256":sha256_file(a.vocal),
                  "reference_audio_sha256":sha256_file(a.reference_audio),
                  "vocal_duration_seconds":len(x)/SAMPLE_RATE,"reference_duration_seconds":len(ref)/SAMPLE_RATE,
                  "vocal_rms_dbfs":dbfs(x),"reference_rms_dbfs":dbfs(ref),
                  "before":compare_starts(cues,rc),
                  "note":"Onsets are estimates from supplied timelines; not a verified musical match."}
        if a.command=="trim-pauses":
            cuts,cap = plan_pauses(x,SAMPLE_RATE,cues,rc,reference_duration=len(ref)/SAMPLE_RATE,
                                  threshold_dbfs=a.threshold_dbfs,min_gap=a.min_gap,guard=a.guard)
            y,shifted = apply_pauses(x,SAMPLE_RATE,cues,cuts)
            write_audio(a.output,y)
            # Only retain source-independent metadata; old token/pause diagnostics
            # refer to the original clock and must not be copied into the new one.
            derived = {k:timing[k] for k in ("schema_version","timebase","lyrics_sha256","track_ids") if k in timing}
            derived.update({"audio":a.output.name,"audio_sha256":sha256_file(a.output),
                            "duration_seconds":len(y)/SAMPLE_RATE,"cues":shifted,
                            "alignment":"Original supplied cues shifted by quiet-gap cuts; review against audio",
                            "parent_audio_sha256":sha256_file(a.vocal)})
            write_json(a.output_timeline,derived)
            report.update({"cuts":cuts,"maximum_eligible_cut_seconds":cap,
                           "removed_seconds":(len(x)-len(y))/SAMPLE_RATE,
                           "edited_duration_seconds":len(y)/SAMPLE_RATE,
                           "remaining_duration_difference_seconds":(len(y)-len(ref))/SAMPLE_RATE,
                           "after":compare_starts(shifted,rc),"threshold_dbfs":a.threshold_dbfs,
                           "minimum_gap_seconds":a.min_gap,"cue_guard_seconds":a.guard,
                           "sample_rate":SAMPLE_RATE,"sung_pcm_unchanged_before_encoding":True})
    else:
        inputs=[a.vocal,a.accompaniment]+([a.match_reference_level] if a.match_reference_level else [])
        outputs=[a.output,a.report]+([a.preview] if a.preview else [])
        reserve_outputs(outputs,inputs)
        target=dbfs(decode(a.match_reference_level)) if a.match_reference_level else a.target_rms_dbfs
        mixed,report=mix_tracks(decode(a.vocal),decode(a.accompaniment),relative_db=a.relative_db,
                                backing_offset=a.backing_offset,target_rms_dbfs=target,
                                ceiling_dbfs=a.ceiling_dbfs)
        report.update({"vocal_audio_sha256":sha256_file(a.vocal),
                       "accompaniment_audio_sha256":sha256_file(a.accompaniment)})
        if a.match_reference_level:
            report["level_reference_audio_sha256"]=sha256_file(a.match_reference_level)
        write_audio(a.output,mixed)
        if a.preview: write_audio(a.preview,mixed)
    write_json(a.report,report)
    print(json.dumps({k:v for k,v in report.items() if k not in {"before","after","cuts"}},indent=2))

if __name__=="__main__": main()
