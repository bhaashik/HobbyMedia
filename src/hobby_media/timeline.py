"""Versioned, source-bound master lyric timeline in original-audio seconds."""
from dataclasses import dataclass, asdict
import hashlib
import json
import math
from pathlib import Path
import tempfile


@dataclass
class Cue:
    start: float
    end: float
    source_groups: list[int]
    text: dict[str,str]
    method: str = "pause-guided; lyric identity inferred from sequence"


def sha256_file(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path,data):
    """Atomically replace a complete UTF-8 JSON file."""
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,mode="w",encoding="utf-8",delete=False) as f:
        tmp=Path(f.name)
        try:
            json.dump(data,f,ensure_ascii=False,indent=2,allow_nan=False)
            f.write("\n")
            f.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def number(x):
    return type(x) in (int,float) and math.isfinite(x)


def materialize_cues(data, groups, duration):
    """Import timings and regenerate text from supplied lyric groups; reject inconsistencies."""
    if not isinstance(data,dict) or not isinstance(data.get("cues"),list) or not data["cues"]:
        raise ValueError("Alignment must contain a nonempty cues array")
    result=[]
    expected=1
    last_end=0.
    for i,row in enumerate(data["cues"],1):
        if not isinstance(row,dict):
            raise ValueError(f"Cue {i}: invalid object")
        src=row.get("source_groups")
        if not isinstance(src,list) or not src or any(type(x) is not int for x in src) or src!=list(range(expected,expected+len(src))) or src[-1]>len(groups):
            raise ValueError(f"Cue {i}: source group IDs must cover lyrics exactly once, in order")
        a,b=row.get("start"),row.get("end")
        if not number(a) or not number(b) or not 0<=a<b<=duration+.05 or a<last_end:
            raise ValueError(f"Cue {i}: invalid, overlapping or out-of-range timestamps")
        text={k:"  /  ".join(groups[j-1][k] for j in src) for k in groups[0]}
        if "text" in row and row["text"]!=text:
            raise ValueError(f"Cue {i}: alignment text differs from supplied lyrics")
        method=row.get("method","imported timing; review against audio")
        if not isinstance(method,str):
            raise ValueError(f"Cue {i}: method must be text")
        result.append(Cue(a,b,src,text,method))
        expected+=len(src); last_end=b
    if expected!=len(groups)+1:
        raise ValueError("Alignment does not cover every source group")
    return result


def verify_sources(data,audio,lyrics,total,*,require_hashes=False):
    if not isinstance(data,dict):
        raise ValueError("Timeline must be a JSON object")
    for key,path in (("audio_sha256",audio),("lyrics_sha256",lyrics)):
        actual=sha256_file(path)
        if require_hashes and key not in data:
            raise ValueError(f"Timeline missing {key}")
        if key in data and data[key]!=actual:
            raise ValueError(f"Timeline is stale: {key} differs")
    if require_hashes and "duration_seconds" not in data:
        raise ValueError("Timeline missing duration_seconds")
    if "duration_seconds" in data and (not number(data["duration_seconds"]) or abs(data["duration_seconds"]-total)>.05):
        raise ValueError("Timeline duration differs from audio")


def make_timeline(data,cues,audio,lyrics,total,track_ids):
    # Preserve backend diagnostics but bind cue text and provenance to current inputs.
    return {**data,"schema_version":1,"timebase":"seconds",
            "audio":Path(audio).name,"audio_sha256":sha256_file(audio),
            "lyrics_sha256":sha256_file(lyrics),"duration_seconds":total,
            "track_ids":list(track_ids),"cues":[asdict(c) for c in cues]}
