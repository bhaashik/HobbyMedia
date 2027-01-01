"""Local, silent visual scenes resolved against the original recording's timeline."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import subprocess
import tempfile

from .timeline import number, read_json


@dataclass(frozen=True)
class Asset:
    path: Path
    kind: str
    source: str
    license: str
    credit: str


@dataclass(frozen=True)
class Scene:
    asset: Asset
    start: float
    end: float
    first_frame: int
    frames: int
    theme: str
    motion: str
    fit: str
    source_start: float
    loop: bool
    fade_frames: int


def _text(value, name):
    if not isinstance(value,str) or not value.strip():
        raise ValueError(f"{name} must be nonempty text")
    return value.strip()


def storyboard_assets(path):
    """Parse local asset definitions; provenance is required, but not authenticated."""
    path=Path(path).resolve()
    data=read_json(path)
    if not isinstance(data,dict) or data.get("schema_version")!=1:
        raise ValueError("Expected storyboard schema_version 1")
    entries=data.get("assets")
    if not isinstance(entries,dict) or not entries:
        raise ValueError("Storyboard requires a keyed assets object")
    assets={}
    for name,row in entries.items():
        if not isinstance(row,dict):
            raise ValueError(f"Invalid asset: {name}")
        file=(path.parent/_text(row.get("path"),"Asset path")).resolve()
        if not file.is_file():
            raise ValueError(f"Visual asset not found: {file}")
        kind=row.get("kind")
        if kind not in {"image","video"}:
            raise ValueError("Visual kind must be image or video")
        assets[name]=Asset(file,kind,_text(row.get("source"),"Asset source"),
                           _text(row.get("license"),"Asset license"),
                           _text(row.get("credit"),"Asset credit"))
    return data,assets


def resolve_storyboard(path,cues,total,fps):
    """Resolve exactly one anchor per scene, with no inserted audio or time changes.

    Source group numbers are 1-based. Only the first group of a merged cue is
    independently timed. A scene must cover at least one output video frame.
    """
    data,assets=storyboard_assets(path)
    rows=data.get("scenes")
    if not isinstance(rows,list) or not rows:
        raise ValueError("Storyboard requires a nonempty scenes array")
    cue_starts={c.source_groups[0]:c.start for c in cues}
    starts=[]
    for i,row in enumerate(rows,1):
        if not isinstance(row,dict) or ("start" in row)==("start_group" in row):
            raise ValueError(f"Scene {i}: specify exactly one of start or start_group")
        if "start_group" in row:
            g=row["start_group"]
            if type(g) is not int or g not in cue_starts:
                raise ValueError(f"Scene {i}: group {g} has no independent cue onset")
            t=cue_starts[g]
        else:
            t=row["start"]
        if not number(t) or not 0<=t<total or (starts and t<=starts[-1]):
            raise ValueError(f"Scene {i}: starts must strictly increase within recording")
        starts.append(float(t))
    if starts[0]!=0:
        raise ValueError("First scene must begin at audio second 0")
    frame_starts=[round(s*fps) for s in starts]+[math.ceil(total*fps)]
    if any(a>=b for a,b in zip(frame_starts,frame_starts[1:])):
        raise ValueError("Every scene must occupy at least one output frame")
    default_fade=data.get("fade_seconds",0.25)
    if not number(default_fade) or not 0<=default_fade<=1:
        raise ValueError("fade_seconds must be between 0 and 1")
    result=[]
    for i,row in enumerate(rows):
        asset_id=row.get("asset")
        if not isinstance(asset_id,str) or asset_id not in assets:
            raise ValueError(f"Scene {i+1}: unknown asset")
        asset=assets[asset_id]
        motion=row.get("motion","zoom_in" if asset.kind=="image" else "still")
        if motion not in {"still","zoom_in","zoom_out"} or asset.kind=="video" and motion!="still":
            raise ValueError("Use still, zoom_in or zoom_out for images; still for video")
        fit=row.get("fit","cover")
        if fit not in {"contain","cover"}:
            raise ValueError("Visual fit must be cover or contain")
        if motion!="still" and fit=="contain":
            raise ValueError("Zoom motion requires cover fit")
        offset=row.get("source_start",0)
        loop=row.get("loop",False)
        if not number(offset) or offset<0 or type(loop) is not bool or (asset.kind=="image" and (offset or loop)) or (loop and offset):
            raise ValueError("Invalid source_start/loop (video only; looping requires zero offset)")
        frames=frame_starts[i+1]-frame_starts[i]
        fade=row.get("fade_seconds",default_fade)
        if not number(fade) or not 0<=fade<=1:
            raise ValueError("fade_seconds must be between 0 and 1")
        result.append(Scene(asset,starts[i],starts[i+1] if i+1<len(starts) else total,
                            frame_starts[i],frames,_text(row.get("theme"),"Scene theme"),
                            motion,fit,float(offset),loop,min(round(fade*fps),frames//3)))
    return result


def scene_report(scenes,fps):
    return {"schema_version":1,"timebase":"seconds","fps":fps,"scenes":[
        {"start":s.start,"end":s.end,"first_frame":s.first_frame,"frames":s.frames,
         "theme":s.theme,"asset":s.asset.path.name,"kind":s.asset.kind,
         "source":s.asset.source,"license":s.asset.license,"credit":s.asset.credit}
        for s in scenes]}


def _fit(width,height,mode):
    if mode=="cover":
        return (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1")
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x101922,setsar=1")


def _probe(path):
    p=subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries",
                      "stream=codec_type,duration:format=duration","-of","json",str(path)],
                     check=True,capture_output=True,text=True)
    d=json.loads(p.stdout)
    if not d.get("streams"):
        raise ValueError(f"No video/image stream: {path}")
    for val in (d["streams"][0].get("duration"),d.get("format",{}).get("duration")):
        try:
            n=float(val)
            if math.isfinite(n) and n>0: return n
        except (ValueError,TypeError): pass
    return None


def _render_scene(scene,target,width,height,fps):
    """Produce a silent CFR clip with exactly the prescribed number of frames."""
    duration=_probe(scene.asset.path)
    needed=scene.frames/fps
    if scene.asset.kind=="video" and (duration is None or
            scene.source_start>=duration or not scene.loop and scene.source_start+needed>duration+1/fps):
        raise ValueError(f"Video is too short for scene: {scene.asset.path}; use another clip or opt into loop")
    cmd=["ffmpeg","-y","-v","error","-filter_threads","2"]
    if scene.asset.kind=="image":
        if scene.motion=="still":
            cmd+=["-loop","1","-framerate",str(fps),"-i",str(scene.asset.path)]
            vf=_fit(width,height,scene.fit)
        else:
            # Oversample before zoompan to reduce integer-pixel motion jitter.
            cmd+=["-i",str(scene.asset.path)]
            progress=f"on/{max(scene.frames-1,1)}"
            zoom=f"1+0.07*{progress}" if scene.motion=="zoom_in" else f"1.07-0.07*{progress}"
            vf=(_fit(width*2,height*2,"cover")+
                f",zoompan=z='{zoom}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':"
                f"d={scene.frames}:s={width}x{height}:fps={fps}")
    else:
        if scene.loop: cmd+=["-stream_loop","-1"]
        if scene.source_start: cmd+=["-ss",str(scene.source_start)]
        cmd+=["-i",str(scene.asset.path)]
        vf=_fit(width,height,scene.fit)+f",fps={fps},tpad=stop_mode=clone:stop_duration={1/fps}"
    vf+=",setsar=1,format=yuv420p"
    if scene.fade_frames:
        f=scene.fade_frames
        vf+=f",fade=t=in:s=0:n={f},fade=t=out:s={scene.frames-f}:n={f}:color=0x101922"
    cmd+=["-vf",vf,"-map","0:v:0","-an","-sn","-dn","-frames:v",str(scene.frames),
          "-c:v","libx264","-preset","ultrafast","-crf","19","-threads","3",
          "-pix_fmt","yuv420p",str(target)]
    subprocess.run(cmd,check=True)
    counts=subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries",
                           "stream=nb_frames","-of","default=nw=1:nk=1",str(target)],
                          check=True,capture_output=True,text=True).stdout.strip()
    if counts!=str(scene.frames):
        raise ValueError(f"Visual clip frame count mismatch: expected {scene.frames}, received {counts}")


def render_visuals(audio,base,total,scenes,*,width,height,fps):
    """Compose synchronized silent scenes, caption overlay, and original recording."""
    from .rendering import compose
    with tempfile.TemporaryDirectory(prefix="hobby-media-visuals-",dir=base.parent) as tmp:
        tmp=Path(tmp)
        clips=[]
        for i,s in enumerate(scenes):
            clip=tmp/f"scene_{i:03d}.mp4"
            print(f"Visual {i+1}/{len(scenes)}: {s.theme} ({s.start:.2f}–{s.end:.2f}s)",flush=True)
            _render_scene(s,clip,width,height,fps)
            clips.append(clip)
        concat=tmp/"scenes.ffconcat"
        concat.write_text("ffconcat version 1.0\n"+"".join(f"file {c.name}\n" for c in clips))
        return compose(audio,base,total,["-f","concat","-safe","1","-i",str(concat)],
                       width=width,height=height,fps=fps,visual=True)
