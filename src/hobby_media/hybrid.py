"""Combine reliable pause boundaries with explicitly accepted CTC split candidates.

Single-group acoustic regions keep their pause boundaries. A merged region can
be split only when two or more CTC runs agree on the internal start times.
This is corroboration of candidate text timing, not ground-truth validation.
"""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
from statistics import median

from .timeline import Cue
from .lyrics import read_groups


def combine(groups, pause, candidates, *, agreement=0.20, tolerance=0.25,
            allow_provisional_splits=False):
    if len(candidates)<2:
        raise ValueError("At least two CTC runs are required for comparison")
    if len(groups)<1:
        raise ValueError("Empty lyric groups")
    indexes=list(range(1,len(groups)+1))
    if [n for c in pause["cues"] for n in c["source_groups"]]!=indexes:
        raise ValueError("Pause regions do not cover source groups exactly")
    for c in candidates:
        if c["audio"]!=pause["audio"] or abs(c["duration_seconds"]-pause["duration_seconds"])>.05:
            raise ValueError("Candidate audio does not match pause alignment")
        if [x["source_groups"] for x in c["cues"]]!=[[i] for i in indexes]:
            raise ValueError("CTC must provide one cue per source group")
        if any(x["text"] != groups[i] for i,x in enumerate(c["cues"])):
            raise ValueError("Candidate text differs from supplied lyrics")
    report, result=[],[]
    for region in pause["cues"]:
        src = region["source_groups"]
        a,b = region["start"],region["end"]
        splits=[]
        starts = [[c["cues"][n-1]["start"] for c in candidates] for n in src]
        for n, values in zip(src[1:],starts[1:]):
            if max(values)-min(values)>agreement or min(values)<=a+.15 or max(values)>=b-.15:
                raise ValueError(f"Runs disagree or place split outside region for group {n}")
            split=round(median(values),3)
            previous_ends=[c["cues"][n-2]["end"] for c in candidates]
            if any(x>split+.05 for x in previous_ends):
                raise ValueError(f"Previous CTC cue overlaps proposed internal split for {n}")
            splits.append(split)
        if splits and not allow_provisional_splits:
            raise ValueError(f"Groups {src} need a provisional split; use --allow-provisional-splits after review")
        boundaries=[a,*splits,b]
        if any(y-x<.15 for x,y in zip(boundaries,boundaries[1:])):
            raise ValueError(f"Too-short/inverted split for group {src}")
        for i,n in enumerate(src):
            values=starts[i]
            ends=[c["cues"][n-1]["end"] for c in candidates]
            evidence=[c.get("ctc_diagnostics",[{}]*len(groups))[n-1].get("geometric_mean_token_probability") for c in candidates]
            within=[a-tolerance<=x<y<=b+tolerance for x,y in zip(values,ends)]
            method="pause onset/end; CTC compared, subject to review"
            if splits: method="pause outer boundaries; provisional CTC-derived internal split"
            result.append(Cue(boundaries[i],boundaries[i+1],[n],groups[n-1],method))
            report.append({"source_group":n,"pause_region":src,"pause_start":a,"pause_end":b,
                           "ctc_starts":values,"ctc_ends":ends,"ctc_token_geomeans":evidence,
                           "ctc_spans_inside_pause_region":within,
                           "selected_start":boundaries[i],"selected_end":boundaries[i+1],
                           "internal_split_provisional":bool(splits)})
    return {**pause,
            "alignment":"Hybrid: original pause boundaries except agreed provisional CTC internal splits; CTC estimates uncalibrated and not verified by listening.",
            "cues":[asdict(c) for c in result],"hybrid_diagnostics":report,
            "ctc_candidates":[c.get("acoustic_model",{}) for c in candidates]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("lyrics",type=Path)
    p.add_argument("--pause",type=Path,required=True)
    p.add_argument("--ctc",type=Path,action="append",required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--allow-provisional-splits",action="store_true")
    a=p.parse_args()
    load=lambda p:json.loads(p.read_text(encoding="utf-8"))
    result=combine(read_groups(a.lyrics),load(a.pause),[load(p) for p in a.ctc],
                   allow_provisional_splits=a.allow_provisional_splits)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"{len(result['cues'])} caption groups; {a.output}")
if __name__=="__main__":main()
