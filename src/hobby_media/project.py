"""Project configuration, alignment orchestration and validated rendering."""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
import os
from pathlib import Path
import re

from .alignment import align, detect_phrases, duration
from .captions import export
from .lyrics import Track, LEGACY_TRACKS, read_groups, track_dicts, validate_tracks
from .rendering import render
from .timeline import materialize_cues, make_timeline, read_json, verify_sources, write_json

METHODS={"pause","import","punjabi_ctc","hybrid"}


@dataclass(frozen=True)
class SongProject:
    manifest: Path
    title: str
    audio: Path
    lyrics: Path
    lyrics_format: str
    tracks: tuple[Track,...]
    alignment: dict
    timeline: Path
    output: Path
    output_name: str
    mode: str
    width: int
    height: int
    fps: int
    storyboard: Path | None = None

    @property
    def track_ids(self):
        return [t.id for t in self.tracks]

    def resolve(self,path):
        if not isinstance(path,str) or not path.strip():
            raise ValueError("Project paths must be nonempty strings")
        return (self.manifest.parent/Path(path)).resolve()

    def groups(self):
        return read_groups(self.lyrics,self.tracks,self.lyrics_format)


def _manifest_path(path):
    path=Path(path)
    return (path/"project.json" if path.is_dir() or path.suffix.lower()!=".json" else path).resolve()


def load_project(path):
    manifest=_manifest_path(path)
    data=read_json(manifest)
    if not isinstance(data,dict) or data.get("schema_version")!=1:
        raise ValueError("Expected project schema_version 1")
    title=data.get("title")
    if not isinstance(title,str) or not title.strip() or any(c in title for c in "\r\n"):
        raise ValueError("Title must be a nonempty single line")
    def resolve(key,default=None):
        value=data.get(key,default)
        if not isinstance(value,str) or not value.strip():
            raise ValueError(f"Missing or invalid project path: {key}")
        return (manifest.parent/Path(value)).resolve()
    audio,lyrics=resolve("audio"),resolve("lyrics")
    if audio==lyrics or not audio.is_file() or not lyrics.is_file():
        raise ValueError("Project requires distinct existing audio and lyrics files")
    tracks_data=data.get("tracks")
    if not isinstance(tracks_data,list):
        raise ValueError("Project tracks must be an array")
    tracks=tuple(Track(**x) for x in tracks_data)
    validate_tracks(tracks)
    fmt=data.get("lyrics_format","blocks")
    if fmt not in {"blocks","json","legacy-gurmukhi"}:
        raise ValueError("Invalid lyrics_format")
    alignment=data.get("alignment",{})
    if not isinstance(alignment,dict) or alignment.get("method") not in METHODS:
        raise ValueError("Alignment method must be pause, import, punjabi_ctc or hybrid")
    output=resolve("output","output")
    timeline=resolve("timeline","output/timeline.json")
    if timeline in {audio,lyrics,manifest} or output in {audio,lyrics,manifest}:
        raise ValueError("Output/timeline cannot overwrite an input")
    output_name=data.get("output_name",re.sub(r"[^a-z0-9_-]+","_",title.lower()).strip("_") or "lyrics")
    if not isinstance(output_name,str) or not re.fullmatch(r"[a-zA-Z0-9_-]+",output_name):
        raise ValueError("output_name must contain only letters, digits, _ or -")
    settings=data.get("render",{})
    if not isinstance(settings,dict):
        raise ValueError("render must be an object")
    mode=settings.get("mode","scroll")
    width,height,fps=settings.get("width",1920),settings.get("height",1080),settings.get("fps",30)
    if mode not in {"scroll","single"}:
        raise ValueError("Caption mode must be scroll or single")
    if any(type(x) is not int for x in (width,height,fps)) or (width,height) not in {(1280,720),(1920,1080),(2560,1440),(3840,2160)} or fps not in {24,25,30,50,60}:
        raise ValueError("Supported resolution: 720p, 1080p, 1440p, 2160p (16:9); fps: 24,25,30,50,60")
    storyboard=resolve("storyboard") if "storyboard" in data else None
    p=SongProject(manifest,title,audio,lyrics,fmt,tracks,alignment,timeline,output,output_name,mode,width,height,fps,storyboard)
    backend_inputs=[]
    method=alignment["method"]
    if method=="import":
        backend_inputs=[p.resolve(alignment.get("path"))]
    elif method=="hybrid":
        raws=alignment.get("ctc_candidates")
        if not isinstance(raws,list) or len(raws)<2:
            raise ValueError("hybrid requires at least two ctc_candidates paths")
        backend_inputs=[p.resolve(alignment.get("pause")),*[p.resolve(s) for s in raws]]
    elif method=="punjabi_ctc":
        if "gurmukhi" not in p.track_ids:
            raise ValueError("Punjabi CTC requires a source track named gurmukhi")
        model_dir=p.resolve(alignment.get("model_dir"))
        if not model_dir.is_dir():
            raise ValueError(f"Model directory not found: {model_dir}")
        backend_inputs=list(model_dir.iterdir())
    if method in {"import","hybrid"} and not all(path.is_file() for path in backend_inputs):
        raise ValueError("Required alignment input file not found")
    protected={audio,lyrics,manifest,*backend_inputs}
    targets={timeline,*[(p.output/(p.output_name+"."+ext)).resolve()
                        for ext in ("json","srt","lrc","ass","mp4")]}
    expected_targets=6
    if storyboard:
        from .visuals import storyboard_assets
        _,assets=storyboard_assets(storyboard)
        protected.update([storyboard,*[a.path for a in assets.values()]])
        targets.add((p.output/(p.output_name+".scenes.json")).resolve())
        expected_targets+=1
    if timeline in protected or len(targets)!=expected_targets or targets & protected:
        raise ValueError("Output paths conflict with input files or master timeline")
    if method=="punjabi_ctc" and "emissions" in alignment:
        cache=p.resolve(alignment["emissions"])
        if cache in protected | targets:
            raise ValueError("Emission cache must not overwrite inputs or exports")
    return p


def create_alignment(p,*,force=False):
    if p.timeline.exists() and not force:
        raise ValueError("Master timeline already exists; use --force to replace it after review")
    groups=p.groups()
    total=duration(p.audio)
    options=p.alignment
    method=options["method"]
    if method=="pause":
        phrases=detect_phrases(p.audio,
            threshold=options.get("threshold",-35.0),
            silence_duration=options.get("silence_duration",.20),
            merge_silences=options.get("merge_silences",.18),
            min_gap=options.get("min_gap",.30),
            first_start=options.get("first_start",0.0))
        from dataclasses import asdict
        candidate={"alignment":"Pause-guided; text identity inferred by source order. Review before use.",
                   "cues":[asdict(c) for c in align(groups,phrases,options.get("merge",[]))]}
    elif method=="import":
        source=options.get("path")
        candidate=read_json(p.resolve(source))
        verify_sources(candidate,p.audio,p.lyrics,total)
        candidate.setdefault("alignment","Imported timing; review against recording")
    elif method=="punjabi_ctc":
        if "gurmukhi" not in p.track_ids:
            raise ValueError("Punjabi CTC requires a source track named gurmukhi")
        model_dir=p.resolve(options.get("model_dir"))
        cache=p.resolve(options["emissions"]) if "emissions" in options else None
        if cache and cache in {p.audio,p.lyrics,p.manifest,p.timeline}:
            raise ValueError("Emission cache must not overwrite source files")
        # Fail closed: the CTC backend runs only with inherited network isolation.
        from .offline_exec import restrict_network
        restrict_network()
        from .ctc import align_recording
        candidate=align_recording(p.audio,groups,model_dir,emissions=cache,
            chunk=options.get("chunk",12.0),context=options.get("context",1.5),
            threads=options.get("threads",4),analysis_tempo=options.get("analysis_tempo",1.0))
    else:
        from .hybrid import combine
        raws=options.get("ctc_candidates")
        if not isinstance(raws,list) or len(raws)<2:
            raise ValueError("hybrid requires at least two ctc_candidates paths")
        pause=read_json(p.resolve(options["pause"]))
        candidates=[read_json(p.resolve(s)) for s in raws]
        for d in [pause,*candidates]:
            verify_sources(d,p.audio,p.lyrics,total)
            materialize_cues(d,groups,total)
        allow=options.get("allow_provisional_splits",False)
        if type(allow) is not bool:
            raise ValueError("allow_provisional_splits must be boolean")
        candidate=combine(groups,pause,candidates,allow_provisional_splits=allow)
    verify_sources(candidate,p.audio,p.lyrics,total)
    cues=materialize_cues(candidate,groups,total)
    timeline=make_timeline(candidate,cues,p.audio,p.lyrics,total,p.track_ids)
    write_json(p.timeline,timeline)
    return timeline


def load_timeline(p):
    groups=p.groups()
    data=read_json(p.timeline)
    if data.get("schema_version")!=1 or data.get("timebase")!="seconds" or set(data.get("track_ids",[]))!=set(p.track_ids):
        raise ValueError("Master timeline version/timebase/tracks do not match project; align again")
    total=duration(p.audio)
    verify_sources(data,p.audio,p.lyrics,total,require_hashes=True)
    return data,materialize_cues(data,groups,total),total


def visual_plan(p):
    """Planning packet for a human or a user-chosen visual generation workflow."""
    _,cues,total=load_timeline(p)
    return {"title":p.title,"duration_seconds":total,"timebase":"seconds",
            "instructions":("Propose visual themes from the supplied text, not from the singer. "
                "The first scene starts at 0; later scenes anchor to the first source group "
                "of an independently timed cue. Use only authorized local assets or newly "
                "generated visuals. Record provenance; do not depict imagined historical "
                "events as documentary footage. Do not change lyrics or audio timing."),
            "cues":[{"start":c.start,"end":c.end,"source_groups":c.source_groups,
                     "text":c.text} for c in cues]}


def render_project(p,*,no_render=False):
    data,cues,total=load_timeline(p)
    scenes=None
    if p.storyboard:
        from .visuals import resolve_storyboard, scene_report, render_visuals
        scenes=resolve_storyboard(p.storyboard,cues,total,p.fps)
    base=export(cues,p.audio,p.output,p.title,total,p.mode=="scroll",data,p.tracks,p.output_name)
    if scenes:
        write_json(base.with_suffix(".scenes.json"),scene_report(scenes,p.fps))
        if not no_render:
            return render_visuals(p.audio,base,total,scenes,width=p.width,height=p.height,fps=p.fps)
    if not no_render:
        return render(p.audio,base,total,width=p.width,height=p.height,fps=p.fps)
    return base


def init_project(path,title,audio,lyrics,track_ids,lyrics_format="blocks"):
    manifest=_manifest_path(path)
    if not title.strip() or any(c in title for c in "\r\n"):
        raise ValueError("Title must be a nonempty single line")
    if manifest.exists():
        raise ValueError(f"Project already exists: {manifest}")
    audio,lyrics=Path(audio).resolve(),Path(lyrics).resolve()
    if not audio.is_file() or not lyrics.is_file() or audio==lyrics:
        raise ValueError("Provide distinct existing audio and lyrics files")
    size=min(44,round(220/max(1,len(track_ids)-1)))
    fonts={"gurmukhi":"Noto Sans Gurmukhi","devanagari":"Noto Sans Devanagari","urdu":"Noto Nastaliq Urdu",
           "malayalam":"Noto Sans Malayalam","bengali":"Noto Sans Bengali","tamil":"Noto Sans Tamil",
           "telugu":"Noto Sans Telugu","kannada":"Noto Sans Kannada","gujarati":"Noto Sans Gujarati","odia":"Noto Sans Oriya"}
    tracks=tuple(Track(t,fonts.get(t,"Noto Sans"),size,"F4D692" if i==0 else "F3F0EA") for i,t in enumerate(track_ids))
    if lyrics_format=="legacy-gurmukhi":
        tracks=LEGACY_TRACKS
    validate_tracks(tracks)
    read_groups(lyrics,tracks,lyrics_format)
    config={"schema_version":1,"title":title,"audio":os.path.relpath(audio,manifest.parent),
            "lyrics":os.path.relpath(lyrics,manifest.parent),"lyrics_format":lyrics_format,
            "tracks":track_dicts(tracks),"alignment":{"method":"pause"},
            "timeline":"output/timeline.json","output":"output",
            "render":{"mode":"scroll","width":1920,"height":1080,"fps":30}}
    write_json(manifest,config)
    return manifest


def project_main(argv=None):
    parser=argparse.ArgumentParser(description="HobbyMedia: reusable multilingual lyric-video projects",
        epilog="Legacy usage: hobby-media AUDIO LYRICS [--title TITLE --alignment FILE ...]")
    sub=parser.add_subparsers(dest="command",required=True)
    init=sub.add_parser("init",help="Create a song project from existing files")
    init.add_argument("--project",required=True,type=Path)
    init.add_argument("--title",required=True)
    init.add_argument("--audio",required=True,type=Path)
    init.add_argument("--lyrics",required=True,type=Path)
    init.add_argument("--tracks",nargs="+",default=["devanagari","roman","english"])
    init.add_argument("--lyrics-format",choices=["blocks","json","legacy-gurmukhi"],default="blocks")
    for name,help_text in [("validate","Validate project and current timeline"),("align","Create master alignment timeline"),("render","Export captions and render video"),("plan-visuals","Export a local visual planning packet as JSON")]:
        cmd=sub.add_parser(name,help=help_text)
        cmd.add_argument("--project",required=True,type=Path)
        if name=="align":cmd.add_argument("--force",action="store_true")
        if name=="render":cmd.add_argument("--no-render",action="store_true")
    args=parser.parse_args(argv)
    try:
        if args.command=="init":
            print(init_project(args.project,args.title,args.audio,args.lyrics,args.tracks,args.lyrics_format))
        else:
            p=load_project(args.project)
            if args.command=="validate":
                groups=p.groups()
                if p.timeline.exists():
                    _,cues,total=load_timeline(p)
                    print(f"Valid project: {len(groups)} lyric groups, {len(cues)} timeline cues, {total:.2f}s")
                    if p.storyboard:
                        from .visuals import resolve_storyboard
                        scenes=resolve_storyboard(p.storyboard,cues,total,p.fps)
                        print(f"Valid storyboard: {len(scenes)} timed scenes")
                else:
                    print(f"Valid project: {len(groups)} lyric groups; no master timeline yet")
            elif args.command=="plan-visuals":
                print(json.dumps(visual_plan(p),ensure_ascii=False,indent=2))
            elif args.command=="align":
                d=create_alignment(p,force=args.force)
                print(f"{len(d['cues'])} cues: {p.timeline}")
            else:
                print(render_project(p,no_render=args.no_render))
    except (ValueError,KeyError,TypeError,FileNotFoundError) as e:
        parser.exit(2,f"Error: {e}\n")
