"""Pause-guided lyric rendering using FFmpeg and libass.

Only align supplied lyrics; this is not ASR or a forced-alignment engine.
"""
from __future__ import annotations
import argparse
from dataclasses import dataclass, asdict
import json
from pathlib import Path
import re
import subprocess

LANGS = ("gurmukhi", "devanagari", "roman", "english")
FONTS = ("Noto Sans Gurmukhi", "Noto Sans Devanagari", "Noto Sans", "Noto Sans")
SIZES = (54, 50, 36, 34)
OFFSETS = (-88, -22, 38, 92)
CENTER, STEP = 540, 280
WIDTH, HEIGHT = 1920, 1080

@dataclass
class Cue:
    start: float
    end: float
    source_groups: list[int]
    text: dict[str, str]
    method: str = "pause-guided; lyric identity inferred from sequence"

def run(args):
    return subprocess.run(args, check=True, capture_output=True, text=True)

def read_groups(path: Path):
    result = []
    for index, group in enumerate(re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()), 1):
        lines = group.splitlines()
        if len(lines) != 4:
            raise ValueError(f"Group {index}: expected four nonempty lines, got {len(lines)}")
        gur = [line for line in lines[:2] if any("\u0a00" <= c <= "\u0a7f" for c in line)]
        dev = [line for line in lines[:2] if any("\u0900" <= c <= "\u0954" for c in line)]
        if len(gur) != 1 or len(dev) != 1:
            raise ValueError(f"Group {index}: expected a Gurmukhi and a Devanagari line")
        result.append(dict(zip(LANGS, [gur[0], dev[0], lines[2], lines[3]])))
    return result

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
    # merges are 1-based source indices, each pair explicitly authorized by review
    merged = []
    i = 0
    merges = set(merges)
    if any(x < 1 or x >= len(groups) or x+1 in merges for x in merges):
        raise ValueError("Merge indices must identify disjoint adjacent groups")
    while i < len(groups):
        n = 2 if i+1 in merges else 1
        src = list(range(i+1,i+n+1))
        block = {k:"  /  ".join(groups[j][k] for j in range(i,i+n)) for k in LANGS}
        merged.append((src,block))
        i += n
    if len(merged) != len(phrases):
        raise ValueError(f"{len(merged)} lyric groups and {len(phrases)} acoustic phrases: review alignment, do not assume a match")
    return [Cue(a,b,src,block, "pause-guided; adjacent source groups combined, no clear boundary" if len(src)>1 else "pause-guided; lyric identity inferred from sequence")
            for (src,block),(a,b) in zip(merged,phrases)]

def ass_time(t):
    n = round(max(0,t)*100)
    return f"{n//360000}:{n//6000%60:02d}:{n//100%60:02d}.{n%100:02d}"

def srt_time(t):
    n = round(max(0,t)*1000)
    return f"{n//3600000:02d}:{n//60000%60:02d}:{n//1000%60:02d},{n%1000:03d}"

def lrc_time(t):
    n = round(max(0,t)*100)
    return f"[{n//6000:02d}:{n//100%60:02d}.{n%100:02d}]"

def esc(s):
    # ASS command-delimiters must not be interpreted as override tags.
    return s.replace("\\","／").replace("{","｛").replace("}","｝")

def ass_color(hex_rgb):
    return "&H" + hex_rgb[4:6] + hex_rgb[2:4] + hex_rgb[:2] + "&"

ACTIVE = ["F4D692","F3F0EA","CFDBE6","D4D9DF"]
MUTED = ["87919C","87919C","788592","788592"]

def write_ass(cues, path: Path, total, title, scroll=True):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes
WrapStyle: 2
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Base,Noto Sans,36,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events=[]
    def ev(a,b,tag,txt,layer=1):
        if b>a+.009:
            events.append(f"Dialogue: {layer},{ass_time(a)},{ass_time(b)},Base,,0,0,0,,{{{tag}}}{esc(txt)}")
    def text_group(idx, a, b, role, end_role=None, fade=None):
        if not 0 <= idx < len(cues): return
        for j,k in enumerate(LANGS):
            y0 = CENTER + role*STEP + OFFSETS[j]
            y1 = CENTER + (end_role if end_role is not None else role)*STEP + OFFSETS[j]
            if max(y0,y1) < 80 or min(y0,y1)>1000: continue
            tags = rf"\an5\fn{FONTS[j]}\fs{SIZES[j]}\clip(50,105,1870,995)"
            c0 = (ACTIVE if role == 0 else MUTED)[j]
            c1 = (ACTIVE if end_role == 0 else MUTED)[j]
            tags += rf"\c{ass_color(c0)}"
            if end_role is None:
                tags += rf"\pos(960,{y0})"
            else:
                ms=round((b-a)*1000)
                tags += rf"\move(960,{y0},960,{y1},0,{ms})"
                tags += rf"\t(0,{ms},\c{ass_color(c1)})"
                if fade == "in": tags += rf"\fad({ms},0)"
                if fade == "out": tags += rf"\fad(0,{ms})"
            ev(a,b,tags,cues[idx].text[k])
    ev(0,total,r"\an7\pos(86,47)\fs34\b1\c&H92D6F4&",title)
    # Blank lead-in; first caption appears at vocal onset. Retain captions during short breaths.
    for i,c in enumerate(cues):
        if not scroll:
            text_group(i,c.start,c.end,0)
            continue
        start = c.start
        end = cues[i+1].start if i+1 < len(cues) else total
        transition = 0.0 if i+1 == len(cues) else min(.32, max(0.0,(end-c.end)*.85))
        steady_end=end-transition
        for role in (-1,0,1):
            text_group(i+role,start,steady_end,role)
        if transition > .02:
            for role in (-1,0,1,2):
                text_group(i+role,steady_end,end,role,role-1,
                           fade="out" if role==-1 else "in" if role==2 else None)
        elif end>steady_end:
            for role in (-1,0,1): text_group(i+role,steady_end,end,role)
    path.write_text(header+"\n".join(events)+"\n",encoding="utf-8")

def export(cues, audio, outdir, title, total, scroll, alignment_data=None):
    outdir.mkdir(parents=True,exist_ok=True)
    stem="ik_onkar" if title.lower()=="ik onkar" else re.sub(r"[^a-z0-9_-]+","_",title.lower()).strip("_") or "lyrics"
    base=outdir/stem
    json_path=base.with_suffix(".json")
    json_path.write_text(json.dumps({"alignment":"Acoustic pause detection plus supplied group order; no ASR or human listening. Review against the recording.", **(alignment_data or {}), "audio":audio.name,"duration_seconds":total,"cues":[asdict(c) for c in cues]},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    base.with_suffix(".srt").write_text("\n".join(f"{i}\n{srt_time(c.start)} --> {srt_time(c.end)}\n"+"\n".join(c.text[k] for k in LANGS)+"\n" for i,c in enumerate(cues,1)),encoding="utf-8")
    base.with_suffix(".lrc").write_text("\n".join(lrc_time(c.start)+" | ".join(c.text[k] for k in LANGS) for c in cues)+"\n",encoding="utf-8")
    ass=base.with_suffix(".ass")
    write_ass(cues,ass,total,title,scroll)
    return base

def render(audio, base, total):
    # AAC for broadly compatible MP4 playback. No pitch, tempo, or volume effects.
    video=base.with_suffix(".mp4")
    filters = "drawbox=x=0:y=392:w=iw:h=296:color=0x1b2733:t=fill,drawbox=x=84:y=392:w=1752:h=2:color=0x344454:t=fill,drawbox=x=84:y=686:w=1752:h=2:color=0x344454:t=fill,ass="+str(base.with_suffix(".ass").name)
    cmd=["ffmpeg","-y","-v","warning","-f","lavfi","-i",f"color=c=0x101922:s={WIDTH}x{HEIGHT}:r=30",
         "-i",str(audio.resolve()),"-vf",filters,"-map","0:v:0","-map","1:a:0","-t",str(total),
         "-c:v","libx264","-preset","fast","-crf","19","-threads","4","-pix_fmt","yuv420p",
         "-c:a","aac","-b:a","256k","-movflags","+faststart",str(video.resolve())]
    subprocess.run(cmd,cwd=base.parent,check=True)
    return video

def main():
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
    args=p.parse_args()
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
if __name__=="__main__": main()
