"""HobbyMedia CLI: project commands and the original single-song interface."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

# Retain the previous import surface for callers and standalone backends.
from .lyrics import read_groups
from .timeline import Cue
from .alignment import duration, detect_phrases, align, run
from .captions import ass_time, srt_time, lrc_time, write_ass, export
from .rendering import render

def legacy_main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("audio",type=Path); p.add_argument("lyrics",type=Path)
    p.add_argument("--title",default="Lyrics"); p.add_argument("--output",type=Path,default=Path("output"))
    p.add_argument("--merge",action="append",type=int,default=[],help="Combine this 1-based group and the next when sung without a clear pause")
    p.add_argument("--first-start",type=float,default=0.0)
    p.add_argument("--threshold",type=float,default=-35.0)
    p.add_argument("--min-gap",type=float,default=.30)
    p.add_argument("--single",action="store_true",help="One group at a time instead of scroll")
    p.add_argument("--alignment",type=Path,help="Reuse an edited alignment JSON (skips pause detection)")
    p.add_argument("--no-render",action="store_true")
    args=p.parse_args(argv)
    audio=args.audio.resolve(); total=duration(audio)
    alignment_data = None
    if args.alignment:
        alignment_data=json.loads(args.alignment.read_text(encoding="utf-8"))
        cues=[Cue(**x) for x in alignment_data["cues"]]
    else:
        cues=align(read_groups(args.lyrics),detect_phrases(audio,threshold=args.threshold,min_gap=args.min_gap,first_start=args.first_start),args.merge)
    if not cues or any(not (0<=c.start<c.end<=total+.05) for c in cues) or any(x.end>y.start for x,y in zip(cues,cues[1:])):
        raise ValueError("Invalid, overlapping or out-of-order caption times")
    base=export(cues,audio,args.output.resolve(),args.title,total,not args.single,alignment_data)
    print(f"{len(cues)} cues / {total:.2f}s; exports: {base}",flush=True)
    if not args.no_render: print(render(audio,base,total))

def main(argv=None):
    argv=list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in {"init", "validate", "align", "render", "plan-visuals"}:
        from .project import project_main
        return project_main(argv)
    if not argv or argv[0] in {"-h", "--help"}:
        from .project import project_main
        return project_main(["--help"])
    return legacy_main(argv)

if __name__=="__main__":
    main()
