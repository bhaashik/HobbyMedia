"""Pause-based alignment; mismatched phrase counts require review."""
from pathlib import Path
import re
import subprocess
from .timeline import Cue

def run(args):
    return subprocess.run(args, check=True, capture_output=True, text=True)

def duration(path: Path):
    return float(run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",str(path)]).stdout)

def detect_phrases(audio: Path, threshold=-35.0, silence_duration=.20, merge_silences=.18, min_gap=.30, first_start=0.0):
    info = run(["ffmpeg","-hide_banner","-i",str(audio),"-af",f"silencedetect=noise={threshold}dB:d={silence_duration}","-f","null","-"]).stderr
    raw = []
    start = None
    for line in info.splitlines():
        if m := re.search(r"silence_start: (-?[\d.]+)", line):
            start = max(0.0,float(m.group(1)))
        if m := re.search(r"silence_end: ([\d.]+)", line):
            if start is not None:
                raw.append((start,float(m.group(1))))
                start = None
    total = duration(audio)
    if start is not None: raw.append((start,total))
    gaps = []
    for a,b in raw:
        if gaps and a-gaps[-1][1] <= merge_silences:
            gaps[-1] = (gaps[-1][0], b)
        else: gaps.append((a,b))
    result = []
    cursor = first_start
    for a,b in gaps:
        if b-a >= min_gap or total-b < .07:
            if a-cursor >= .15: result.append((cursor,a))
            cursor = max(cursor,b)
    if total-cursor >= .15: result.append((cursor,total))
    return [(round(a,3),round(b,3)) for a,b in result]

def align(groups, phrases, merges=()):
    if not groups:
        raise ValueError("No lyric groups")
    # merges are 1-based source indices, each pair explicitly authorized by review
    merged = []
    i = 0
    merges = set(merges)
    if any(x < 1 or x >= len(groups) or x+1 in merges for x in merges):
        raise ValueError("Merge indices must identify disjoint adjacent groups")
    while i < len(groups):
        n = 2 if i+1 in merges else 1
        src = list(range(i+1,i+n+1))
        block = {k:"  /  ".join(groups[j][k] for j in range(i,i+n)) for k in groups[0]}
        merged.append((src,block))
        i += n
    if len(merged) != len(phrases):
        raise ValueError(f"{len(merged)} lyric groups and {len(phrases)} acoustic phrases: review alignment, do not assume a match")
    return [Cue(a,b,src,block, "pause-guided; adjacent source groups combined, no clear boundary" if len(src)>1 else "pause-guided; lyric identity inferred from sequence")
            for (src,block),(a,b) in zip(merged,phrases)]
