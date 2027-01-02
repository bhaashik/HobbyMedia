"""Non-destructive audio preparation, quiet-gap editing and fixed-track mixing."""
from __future__ import annotations
from pathlib import Path
import math
import subprocess
import tempfile

import numpy as np
from scipy.io import wavfile
from scipy.optimize import lsq_linear

from .timeline import number, sha256_file, write_json

SAMPLE_RATE = 44100


def decode(path, sample_rate=SAMPLE_RATE):
    """Decode to stereo float PCM. Never normalize, retime or pitch-shift."""
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0",
        "-ar", str(sample_rate), "-ac", "2", "-f", "f32le", "-"
    ])
    return validate_audio(np.frombuffer(raw, dtype="<f4").reshape(-1, 2).copy())


def validate_audio(x):
    x = np.asarray(x, dtype=np.float32)
    if x.ndim != 2 or x.shape[1] != 2 or not len(x) or not np.isfinite(x).all():
        raise ValueError("Expected finite, nonempty stereo PCM [samples, 2]")
    return x


def rms(x):
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def dbfs(x):
    return 20 * math.log10(max(rms(x), 1e-20))


def reserve_outputs(paths, inputs=()):
    outputs = [Path(p).resolve() for p in paths]
    if len(set(outputs)) != len(outputs) or set(outputs) & {Path(p).resolve() for p in inputs}:
        raise ValueError("Outputs must be distinct from each other and all inputs")
    for path in outputs:
        if path.exists():
            raise FileExistsError(f"Output already exists: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)


def write_audio(path, x, sample_rate=SAMPLE_RATE):
    """Write a new lossless float WAV or listening MP3, atomically."""
    path = Path(path)
    if path.suffix.lower() not in {".wav", ".mp3"}:
        raise ValueError("Audio output must use .wav or .mp3")
    reserve_outputs([path])
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        wav = Path(tmp) / "audio.wav"
        wavfile.write(wav, sample_rate, validate_audio(x))
        if path.suffix.lower() == ".wav":
            wav.replace(path)
        else:
            encoded = Path(tmp) / "audio.mp3"
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav),
                            "-map_metadata", "-1", "-c:a", "libmp3lame",
                            "-b:a", "192k", str(encoded)], check=True)
            encoded.replace(path)


def validate_timing(data, duration, *, ends):
    """Require ordered, matching lyric IDs; reference may have onsets only."""
    rows = data.get("cues") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("Timing JSON requires nonempty cues")
    next_id, last_start, last_end = 1, -1.0, 0.0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid cue")
        ids = row.get("source_groups")
        if (not isinstance(ids, list) or not ids or
            any(type(i) is not int for i in ids) or
            ids != list(range(next_id, next_id + len(ids)))):
            raise ValueError("Cue lyric groups must be contiguous and ordered")
        start = row.get("start")
        if not number(start) or not 0 <= start < duration or start <= last_start:
            raise ValueError("Invalid or non-increasing cue onset")
        if ends:
            end = row.get("end")
            if not number(end) or not start < end <= duration + .05 or start < last_end:
                raise ValueError("Invalid or overlapping cue end")
            last_end = min(end, duration)
        next_id += len(ids)
        last_start = start
    return rows


def check_binding(data, path, duration):
    """Reject missing/stale source hashes; MP3 container padding tolerance."""
    if data.get("audio_sha256") != sha256_file(path):
        raise ValueError("Timing audio_sha256 is missing or differs from input")
    if "duration_seconds" in data:
        if not number(data["duration_seconds"]) or abs(data["duration_seconds"] - duration) > .05:
            raise ValueError("Timing duration differs from decoded input")


def compare_starts(cues, reference, *, offset=0):
    """Compare like-for-like lyric groups. Positive delay means vocal is late."""
    if [c["source_groups"] for c in cues] != [c["source_groups"] for c in reference]:
        raise ValueError("Recordings must have the same lyric grouping; align/review first")
    rows = []
    for vocal, ref in zip(cues, reference):
        delay = vocal["start"] + offset - ref["start"]
        rows.append({"source_groups": vocal["source_groups"],
                     "vocal_start": float(vocal["start"]),
                     "reference_start": float(ref["start"]),
                     "delay_seconds": float(delay)})
    errors = np.array([r["delay_seconds"] for r in rows])
    return {"mean_absolute_seconds": float(np.mean(abs(errors))),
            "median_absolute_seconds": float(np.median(abs(errors))),
            "maximum_absolute_seconds": float(np.max(abs(errors))),
            "last_group_delay_seconds": float(errors[-1]), "phrases": rows}


def plan_pauses(x, sample_rate, cues, reference=None, *, reference_duration=None,
                threshold_dbfs=-50., min_gap=.25, guard=.08, frame_seconds=.01):
    """Find eligible quiet runs only between supplied vocal cue bounds.

    Keep the prescribed gap and guards. With reference onsets, minimize the
    squared cumulative onset error and duration difference by selecting cuts
    within those quiet runs. No cuts inside lyric cues are ever permitted.
    """
    x = validate_audio(x)
    total = len(x) / sample_rate
    validate_timing({"cues": cues}, total, ends=True)
    if (not all(math.isfinite(v) for v in (threshold_dbfs,min_gap,guard,frame_seconds))
        or not -120 <= threshold_dbfs <= -20 or min_gap < 0 or guard < .005
        or not .005 <= frame_seconds <= .05):
        raise ValueError("Invalid quiet gap parameters")
    if reference is not None:
        if reference_duration is None or not math.isfinite(reference_duration) or reference_duration <= 0:
            raise ValueError("Reference duration required")
        validate_timing({"cues": reference}, reference_duration, ends=False)
        compare_starts(cues, reference)
    hop = max(1, round(frame_seconds * sample_rate))
    dt = hop / sample_rate
    frames = x[:len(x)//hop*hop].reshape(-1, hop, 2)
    energies = np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=(1,2)))
    levels = 20*np.log10(np.maximum(energies, 1e-20))
    eligible = []
    for i, (left, right) in enumerate(zip(cues, cues[1:])):
        s = math.ceil((left["end"] + guard)/dt - 1e-9)
        e = math.floor((right["start"] - guard)/dt + 1e-9)
        max_remove = max(0, math.floor((right["start"] - left["end"] - min_gap)/dt + 1e-9))
        if e <= s or max_remove == 0:
            continue
        mask = (levels[s:e] < threshold_dbfs).astype(np.int8)
        edges = np.flatnonzero(np.diff(np.pad(mask, (1,1))))
        if not len(edges):
            continue
        # One contiguous cut per quiet gap; keep a frame at each edge for fades.
        q0, q1 = max(zip(edges[::2],edges[1::2]), key=lambda run: run[1]-run[0])
        q0, q1 = int(q0)+s+1, int(q1)+s-1
        cap = max(0, min(max_remove, q1-q0))
        if cap:
            eligible.append((i, q0, q1, cap))

    caps = np.array([g[3] for g in eligible], dtype=float)*dt
    if reference is not None and len(eligible):
        matrix = np.array([[float(g[0] < i) for g in eligible] for i in range(len(cues))]
                          + [[1.]*len(eligible)])
        targets = np.array([v["start"]-r["start"] for v,r in zip(cues,reference)]
                           + [total-reference_duration])
        result = lsq_linear(matrix, targets, bounds=(0,caps), tol=1e-10)
        if not result.success:
            raise RuntimeError("Quiet gap optimization did not converge")
        wanted = result.x/dt
    else:
        wanted = caps/dt
    cuts = []
    for (i,q0,q1,cap), amount in zip(eligible, wanted):
        n = min(cap, max(0, round(float(amount))))
        if n:
            start = max(q0, min((q0+q1)//2-n//2, q1-n))
            cuts.append({"after_cue": i+1, "start_sample": start*hop,
                         "end_sample": (start+n)*hop})
    return cuts, float(caps.sum())


def apply_pauses(x, sample_rate, cues, cuts, *, fade_seconds=.005):
    """Apply sample-index cuts/fades in gaps; return edited PCM and shifted cues."""
    x = validate_audio(x)
    validate_timing({"cues": cues}, len(x)/sample_rate, ends=True)
    if not math.isfinite(fade_seconds) or not 0 <= fade_seconds <= .005:
        raise ValueError("Fade must be at most 5 ms")
    nfade = round(sample_rate * fade_seconds)
    y = x.copy()
    cursor, chunks, previous_gap = 0, [], 0
    for cut in cuts:
        s,e,i = cut["start_sample"], cut["end_sample"],cut["after_cue"]
        if (any(type(z) is not int for z in (s,e,i)) or not previous_gap < i < len(cues)
            or not cursor+nfade <= s < e <= len(x)-nfade
            or s-nfade < math.ceil(cues[i-1]["end"]*sample_rate)
            or e+nfade > math.floor(cues[i]["start"]*sample_rate)):
            raise ValueError("Cut or fade would overlap a protected vocal cue")
        if nfade:
            y[s-nfade:s] *= np.linspace(1,0,nfade,dtype=np.float32)[:,None]
            y[e:e+nfade] *= np.linspace(0,1,nfade,dtype=np.float32)[:,None]
        chunks.append(y[cursor:s])
        cursor, previous_gap = e, i
    chunks.append(y[cursor:])
    edited = np.concatenate(chunks)
    shifted = []
    for i,c in enumerate(cues):
        removed = sum(q["end_sample"]-q["start_sample"] for q in cuts if q["after_cue"] <= i)
        a,b = round(c["start"]*sample_rate), min(len(x),round(c["end"]*sample_rate))
        if not np.array_equal(x[a:b], edited[a-removed:b-removed]):
            raise RuntimeError("Protected vocal samples changed")
        shifted.append({**c, "start": c["start"]-removed/sample_rate,
                        "end": min(c["end"],len(x)/sample_rate)-removed/sample_rate,
                        "method": str(c.get("method","supplied timing")) + "; quiet-gap cuts only"})
    return edited, shifted


def mix_tracks(vocal, accompaniment, sample_rate=SAMPLE_RATE, *, relative_db=-6.,
               backing_offset=0., target_rms_dbfs=None, ceiling_dbfs=-1.):
    """Mix full-length, fixed-pitch/tempo stems. Offset pads; never truncates.

    relative_db is backing RMS relative to vocal RMS, measured over each
    source's own duration. A common master gain provides peak headroom.
    """
    vocal, accompaniment = validate_audio(vocal),validate_audio(accompaniment)
    if not all(math.isfinite(z) for z in (relative_db, backing_offset, ceiling_dbfs)):
        raise ValueError("Non-finite mix setting")
    if not -60<=relative_db<=20 or abs(backing_offset)>3600 or not -20<=ceiling_dbfs<=0:
        raise ValueError("Mix settings outside supported ranges")
    if target_rms_dbfs is not None and (not math.isfinite(target_rms_dbfs) or not -60<=target_rms_dbfs<=0):
        raise ValueError("Invalid target RMS level")
    vr, ar = rms(vocal), rms(accompaniment)
    if min(vr,ar)<1e-9:
        raise ValueError("Cannot balance a silent track")
    gain = vr/ar * 10**(relative_db/20)
    offset = round(backing_offset*sample_rate)
    vstart, astart = max(0,-offset), max(0,offset)
    total = max(vstart+len(vocal), astart+len(accompaniment))
    out = np.zeros((total,2), dtype=np.float32)
    out[vstart:vstart+len(vocal)] += vocal
    out[astart:astart+len(accompaniment)] += accompaniment * gain
    pre_peak = float(np.max(abs(out)))
    mix_rms = rms(out)
    master = 1. if target_rms_dbfs is None or mix_rms < 1e-20 else 10**(target_rms_dbfs/20)/mix_rms
    master = min(master, 10**(ceiling_dbfs/20)/max(pre_peak,1e-20))
    out *= master
    return out, {"sample_rate":sample_rate,"vocal_seconds":len(vocal)/sample_rate,
                 "accompaniment_seconds":len(accompaniment)/sample_rate,
                 "output_seconds":total/sample_rate,
                 "vocal_start_seconds":vstart/sample_rate,"accompaniment_start_seconds":astart/sample_rate,
                 "vocal_input_rms_dbfs":dbfs(vocal),"accompaniment_input_rms_dbfs":dbfs(accompaniment),
                 "backing_relative_rms_db":relative_db,
                 "accompaniment_gain_db":20*math.log10(gain),
                 "master_gain_db":20*math.log10(master),
                 "vocal_output_rms_dbfs":dbfs(vocal)+20*math.log10(master),
                 "accompaniment_output_rms_dbfs":dbfs(accompaniment)+20*math.log10(gain*master),
                 "target_rms_dbfs":target_rms_dbfs,"output_rms_dbfs":dbfs(out),
                 "output_peak_dbfs":20*math.log10(max(float(np.max(abs(out))),1e-20)),
                 "pitch_shift_semitones":0,"time_stretch":False,
                 "note":"The shorter track is silent outside its recorded duration. A mix is not proof of synchronization."}
