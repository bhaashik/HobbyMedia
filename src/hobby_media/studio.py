"""Local guided-recording studio; browser microphone capture, private local takes."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
from threading import RLock
from urllib.parse import urlsplit
import uuid

import numpy as np

from .alignment import duration
from .audio import SAMPLE_RATE, decode, dbfs, check_binding, validate_timing
from .project import load_project
from .recording import basic_feedback, capture_metadata, forced_feedback
from .timeline import number, read_json, sha256_file, write_json

UI = Path(__file__).with_name("studio_ui")
MAX_BYTES=64*1024*1024
MAX_SECONDS=900
TAKE_ID=re.compile(r"[0-9a-f]{32}")
MIME_EXT={"audio/webm":".webm","audio/ogg":".ogg","audio/mp4":".m4a",
          "audio/wav":".wav","audio/x-wav":".wav","audio/mpeg":".mp3"}
REFERENCE_EXT={".mp3",".wav",".m4a",".ogg",".oga",".opus",".webm",".mp4",".flac"}


def checked_reference(path):
    path=Path(path).resolve()
    if not path.is_file() or path.suffix.lower() not in REFERENCE_EXT:
        raise ValueError("Supply a local browser-playable audio file (MP3 or WAV recommended)")
    seconds=duration(path)
    if not math.isfinite(seconds) or not 0<seconds<=MAX_SECONDS:
        raise ValueError(f"Reference duration must be between 0 and {MAX_SECONDS}s")
    return path,seconds


def reference_cues(timing,groups,seconds):
    rows=validate_timing(timing,seconds,ends=False)
    if rows[-1]["source_groups"][-1]!=len(groups):
        raise ValueError("Reference timing must cover all supplied lyric groups")
    cues=[]
    for i,row in enumerate(rows):
        text={k:"  /  ".join(groups[j-1][k] for j in row["source_groups"]) for k in groups[0]}
        if "text" in row and text!=row["text"]:
            raise ValueError("Reference timing includes different lyric text")
        cue={"start":row["start"],"source_groups":row["source_groups"],"text":text,
             "display_until":rows[i+1]["start"] if i+1<len(rows) else seconds}
        if "end" in row:
            end=row["end"]
            if not number(end) or not row["start"]<end<=cue["display_until"]+.05:
                raise ValueError("Invalid reference cue end")
            cue["end"]=min(end,cue["display_until"])
        cues.append(cue)
    return cues


class Studio:
    def __init__(self,project,reference,reference_timeline,session,*,accompaniment=None,
                 model_dir=None,analysis_tempo=1.):
        p=load_project(project)
        self.reference,self.seconds=checked_reference(reference or p.audio)
        self.reference_rms_dbfs=dbfs(decode(self.reference))
        ref_timing=Path(reference_timeline or p.timeline).resolve()
        timing=read_json(ref_timing)
        check_binding(timing,self.reference,self.seconds)
        self.groups=p.groups()
        lyr_hash=sha256_file(p.lyrics)
        if "lyrics_sha256" in timing and timing["lyrics_sha256"]!=lyr_hash:
            raise ValueError("Reference timeline lyric hash differs")
        self.cues=reference_cues(timing,self.groups,self.seconds)
        self.title=p.title; self.tracks=p.track_ids
        self.accompaniment=None
        if accompaniment:
            self.accompaniment,acc_duration=checked_reference(accompaniment)
            if abs(acc_duration-self.seconds)>.12:
                raise ValueError("Accompaniment must have the same clock and duration as reference")
        self.model_dir=Path(model_dir).resolve() if model_dir else None
        self.analysis_tempo=analysis_tempo
        if self.model_dir:
            if any("gurmukhi" not in g for g in self.groups):
                raise ValueError("Current forced-alignment backend requires Gurmukhi lyrics")
            from .ctc import verify_model
            verify_model(self.model_dir)
            if not .5<=analysis_tempo<=2 or not math.isfinite(analysis_tempo):
                raise ValueError("Analysis tempo must be .5–2")
        self.session=Path(session).resolve()
        self.session.mkdir(parents=True,exist_ok=True)
        self.takes=self.session/"takes"; self.takes.mkdir(exist_ok=True)
        self.binding={"schema_version":1,"title":self.title,"reference_sha256":sha256_file(self.reference),
                      "reference_timing_sha256":sha256_file(ref_timing),"lyrics_sha256":lyr_hash,
                      "accompaniment_sha256":sha256_file(self.accompaniment) if self.accompaniment else None}
        manifest=self.session/"session.json"
        if manifest.exists():
            if read_json(manifest)!=self.binding:
                raise ValueError("Session is bound to different sources; choose another session directory")
        else:
            if any(self.takes.iterdir()):
                raise ValueError("Nonempty takes directory without session binding")
            write_json(manifest,self.binding)
        self.token=secrets.token_urlsafe(32)
        self.lock=RLock()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="hobby-alignment")
        # Recover catalog entries after an interrupted server, without losing raw audio.
        for row in self.list_takes():
            if row["status"]=="analyzing":
                if self.model_dir:
                    self.executor.submit(self.align_take,row["id"])
                else:
                    row["status"]="ready";row["analysis_warning"]="Forced alignment was interrupted; basic feedback retained."
                    write_json(self.take_dir(row["id"])/"take.json",row)

    def close(self):
        self.executor.shutdown(wait=False,cancel_futures=True)

    def config(self):
        return {"title":self.title,"tracks":self.tracks,"duration_seconds":self.seconds,
                "cues":self.cues,"has_accompaniment":self.accompaniment is not None,
                "forced_alignment":self.model_dir is not None,"token":self.token,
                "max_seconds":MAX_SECONDS,"max_bytes":MAX_BYTES,
                "reference_rms_dbfs":self.reference_rms_dbfs,
                "reference_timing_note":"Reference caption onsets are supplied estimates; review the alignment."}

    def take_dir(self,take_id):
        if not TAKE_ID.fullmatch(take_id):
            raise ValueError("Invalid take ID")
        return self.takes/take_id

    def list_takes(self):
        with self.lock:
            rows=[read_json(p/"take.json") for p in self.takes.iterdir()
                  if TAKE_ID.fullmatch(p.name) and (p/"take.json").is_file()]
            return sorted(rows,key=lambda r:r["created_at"],reverse=True)

    def selected(self):
        path=self.session/"selected.json"
        with self.lock:
            if path.exists():
                return read_json(path).get("id")
        return None

    def select(self,take_id):
        with self.lock:
            row=read_json(self.take_dir(take_id)/"take.json")
            if row["status"]=="invalid":
                raise ValueError("Take has no valid audio")
            write_json(self.session/"selected.json",{"id":take_id,"audio_sha256":row["audio_sha256"]})

    def save_take(self,stream,length,mime,metadata):
        meta=capture_metadata(metadata,self.seconds,self.accompaniment is not None)
        if not 0<length<=MAX_BYTES or mime not in MIME_EXT:
            raise ValueError("Unsupported or oversized audio recording")
        ident=uuid.uuid4().hex
        with tempfile.TemporaryDirectory(dir=self.takes,prefix=".incoming-") as temp:
            temp=Path(temp)
            raw=temp/("recording"+MIME_EXT[mime])
            with raw.open("wb") as target:
                remaining=length
                while remaining:
                    block=stream.read(min(remaining,1<<20))
                    if not block:
                        raise ValueError("Incomplete recording upload")
                    target.write(block);remaining-=len(block)
            # Probe before decoding; the user retains a browser download even on failure.
            try:
                seconds=duration(raw)
            except (ValueError,subprocess.CalledProcessError):
                # Some MediaRecorder WebM streams omit container duration. Decode a
                # bounded local copy and use its actual PCM duration instead.
                seconds=None
            if seconds is not None and (not math.isfinite(seconds) or seconds>MAX_SECONDS+1):
                raise ValueError("Recording too long")
            wav=temp/"recording.wav"
            if wav==raw:
                wav=temp/"analysis.wav"
            try:
                subprocess.run(["ffmpeg","-v","error","-i",str(raw),"-map","0:a:0",
                   "-t",str(MAX_SECONDS+1),"-ar",str(SAMPLE_RATE),"-ac","2","-c:a","pcm_f32le",str(wav)],
                   capture_output=True,timeout=120,check=True)
                from scipy.io import wavfile
                rate,x=wavfile.read(wav)
                if rate!=SAMPLE_RATE or len(x)>SAMPLE_RATE*MAX_SECONDS:
                    raise ValueError("Unsupported or excessive recording duration")
                x=np.asarray(x,dtype=np.float32)
                feedback=basic_feedback(x,rate,self.seconds,self.cues,meta)
                feedback["reference_rms_dbfs"]=self.reference_rms_dbfs
                feedback["rms_difference_from_reference_db"]=feedback["rms_dbfs"]-self.reference_rms_dbfs
            except (ValueError,subprocess.CalledProcessError,subprocess.TimeoutExpired) as exc:
                raise ValueError("Could not decode microphone recording") from exc
            if len(x)<SAMPLE_RATE*.05:
                raise ValueError("Recording too short")
            row={"id":ident,"created_at":datetime.now(timezone.utc).isoformat(),
                 "raw_name":raw.name,"wav_name":wav.name,"mime":mime,"audio_sha256":sha256_file(raw),
                 "metadata":meta,"feedback":feedback,"status":"ready"}
            if self.model_dir and feedback["playback_complete"] and feedback["activity_sections"]:
                row["status"]="analyzing"
            write_json(temp/"take.json",row)
            with self.lock:
                temp.rename(self.take_dir(ident))
        if row["status"]=="analyzing":
            self.executor.submit(self.align_take,ident)
        return row

    def align_take(self,ident):
        folder=self.take_dir(ident)
        row=read_json(folder/"take.json")
        try:
            groups=folder/"analysis_groups.json"; out=folder/"ctc_candidate.json"
            write_json(groups,self.groups)
            cmd=[sys.executable,"-m","hobby_media.recording",
                 str(folder/row["wav_name"]),str(groups),str(self.model_dir),str(out),
                 "--tempo",str(self.analysis_tempo)]
            if sys.platform=="linux":
                cmd=[sys.executable,"-m","hobby_media.offline_exec",*cmd]
            with (folder/"ctc.log").open("wb") as log:
                subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
            row["feedback"]["phase_feedback"]=forced_feedback(read_json(out),self.cues,row["metadata"])
            row["feedback"]["notes"].append("Forced timing is provisional: inspect low-evidence phrases before accepting.")
            row["status"]="ready"
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
            row["status"]="ready"
            row["analysis_warning"]="Forced alignment unavailable or unsuccessful; basic feedback retained. See the local take log."
        with self.lock:
            write_json(folder/"take.json",row)


class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"

    def _allowed(self,mutation=False):
        expected=f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host")!=expected:
            return False
        origin=self.headers.get("Origin")
        if origin and origin!=f"http://{expected}":
            return False
        return not mutation or secrets.compare_digest(self.headers.get("X-Studio-Token",""),self.server.studio.token)

    def common(self):
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Permissions-Policy","microphone=(self), camera=(), geolocation=()")

    def json(self,obj,status=200):
        payload=json.dumps(obj,ensure_ascii=False,allow_nan=False).encode("utf-8")
        self.send_response(status);self.common()
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(payload)))
        self.end_headers();self.wfile.write(payload)

    def serve_file(self,path,mime=None,download=None):
        path=Path(path)
        if not path.is_file():
            return self.json({"error":"File not found"},404)
        size=path.stat().st_size;start,end=0,size-1;status=200
        rng=self.headers.get("Range")
        if rng:
            match=re.fullmatch(r"bytes=(\d*)-(\d*)",rng)
            if not match or not any(match.groups()):
                self.send_response(416);self.common();self.send_header("Content-Range",f"bytes */{size}")
                self.send_header("Content-Length","0");self.end_headers();return
            a,b=match.groups()
            if a:
                start=int(a);end=min(size-1,int(b)) if b else size-1
            else:
                start=max(0,size-int(b))
            if not 0<=start<=end<size:
                self.send_response(416);self.common();self.send_header("Content-Range",f"bytes */{size}")
                self.send_header("Content-Length","0");self.end_headers();return
            status=206
        self.send_response(status);self.common()
        self.send_header("Accept-Ranges","bytes")
        self.send_header("Content-Type",mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length",str(end-start+1))
        if status==206:self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
        if download:self.send_header("Content-Disposition",f'attachment; filename="{download}"')
        self.end_headers()
        with path.open("rb") as f:
            f.seek(start);left=end-start+1
            while left:
                block=f.read(min(left,1<<20))
                if not block:break
                self.wfile.write(block);left-=len(block)

    def do_GET(self):
        if not self._allowed():
            return self.json({"error":"Local studio only"},403)
        path=urlsplit(self.path).path
        s=self.server.studio
        try:
            if path in {"/","/app.js","/style.css"}:
                return self.serve_file(UI/("index.html" if path=="/" else path[1:]))
            if path=="/api/config":return self.json(s.config())
            if path=="/api/takes":return self.json({"takes":s.list_takes(),"selected":s.selected()})
            if path=="/media/reference":return self.serve_file(s.reference)
            if path=="/media/accompaniment" and s.accompaniment:return self.serve_file(s.accompaniment)
            if m:=re.fullmatch(r"/api/takes/([0-9a-f]{32})/(audio|download|wav)",path):
                folder=s.take_dir(m[1]);row=read_json(folder/"take.json")
                if m[2]=="wav":return self.serve_file(folder/row["wav_name"],"audio/wav",f"take-{m[1]}.wav")
                return self.serve_file(folder/row["raw_name"],row["mime"],f"take-{m[1]}{Path(row['raw_name']).suffix}" if m[2]=="download" else None)
            self.json({"error":"Not found"},404)
        except FileNotFoundError:self.json({"error":"Take not found"},404)
        except (BrokenPipeError,ConnectionResetError):pass

    def do_POST(self):
        # Close after POST (including errors) so rejected/unread bodies cannot
        # be interpreted as another request on the persistent connection.
        self.close_connection=True
        if not self._allowed(mutation=True):
            return self.json({"error":"Invalid local recording request"},403)
        path=urlsplit(self.path).path;s=self.server.studio
        try:
            if path=="/api/takes":
                length=int(self.headers.get("Content-Length","0"))
                mime=self.headers.get("Content-Type","").split(";")[0].strip().lower()
                meta=json.loads(self.headers.get("X-Recording-Metadata","{}"))
                row=s.save_take(self.rfile,length,mime,meta)
                return self.json(row,201)
            if m:=re.fullmatch(r"/api/takes/([0-9a-f]{32})/select",path):
                s.select(m[1]);return self.json({"selected":m[1]})
            self.json({"error":"Not found"},404)
        except FileNotFoundError:self.json({"error":"Take not found"},404)
        except (ValueError,TypeError,KeyError,json.JSONDecodeError) as exc:
            self.json({"error":str(exc)},400)
        except (BrokenPipeError,ConnectionResetError):pass

    def log_message(self,fmt,*args):
        pass


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",required=True,type=Path)
    p.add_argument("--reference",type=Path,help="User-supplied reference; defaults to project audio")
    p.add_argument("--reference-timeline",type=Path,help="Reference onset/cue JSON bound to the exact reference")
    p.add_argument("--accompaniment",type=Path,help="Optional extracted stereo track on the same clock")
    p.add_argument("--session",required=True,type=Path,help="Local directory for all attempts")
    p.add_argument("--model-dir",type=Path,help="Optional verified Punjabi CTC model")
    p.add_argument("--analysis-tempo",type=float,default=1.)
    p.add_argument("--port",type=int,default=8765)
    a=p.parse_args(argv)
    studio=Studio(a.project,a.reference,a.reference_timeline,a.session,accompaniment=a.accompaniment,
                  model_dir=a.model_dir,analysis_tempo=a.analysis_tempo)
    server=ThreadingHTTPServer(("127.0.0.1",a.port),Handler);server.studio=studio
    print(f"HobbyMedia recording studio: http://127.0.0.1:{server.server_port}/",flush=True)
    print(f"Takes saved locally at {studio.session}. Press Ctrl+C to stop.",flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();studio.close()

if __name__=="__main__":main()
