"""Caption animation and subtitle export."""
from dataclasses import asdict
from pathlib import Path
import json
import re
from .lyrics import LEGACY_TRACKS, track_offsets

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

CENTER, STEP = 540, 280

def write_ass(cues, path: Path, total, title, scroll=True, tracks=LEGACY_TRACKS):
    offsets=track_offsets(tracks)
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
        for j,track in enumerate(tracks):
            k=track.id
            y0 = CENTER + role*STEP + offsets[j]
            y1 = CENTER + (end_role if end_role is not None else role)*STEP + offsets[j]
            if max(y0,y1) < 80 or min(y0,y1)>1000: continue
            tags = rf"\an5\fn{track.font}\fs{track.size}\clip(50,105,1870,995)"
            c0 = track.active if role == 0 else track.muted
            c1 = track.active if end_role == 0 else track.muted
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

def export(cues, audio, outdir, title, total, scroll, alignment_data=None, tracks=LEGACY_TRACKS, stem=None):
    ids=[t.id for t in tracks]
    outdir.mkdir(parents=True,exist_ok=True)
    stem=stem or re.sub(r"[^a-z0-9_-]+","_",title.lower()).strip("_") or "lyrics"
    base=outdir/stem
    json_path=base.with_suffix(".json")
    json_path.write_text(json.dumps({"alignment":"Acoustic pause detection plus supplied group order; no ASR or human listening. Review against the recording.", **(alignment_data or {}), "audio":audio.name,"duration_seconds":total,"cues":[asdict(c) for c in cues]},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    base.with_suffix(".srt").write_text("\n".join(f"{i}\n{srt_time(c.start)} --> {srt_time(c.end)}\n"+"\n".join(c.text[k] for k in ids)+"\n" for i,c in enumerate(cues,1)),encoding="utf-8")
    base.with_suffix(".lrc").write_text("\n".join(lrc_time(c.start)+" | ".join(c.text[k] for k in ids) for c in cues)+"\n",encoding="utf-8")
    ass=base.with_suffix(".ass")
    write_ass(cues,ass,total,title,scroll,tracks)
    return base
