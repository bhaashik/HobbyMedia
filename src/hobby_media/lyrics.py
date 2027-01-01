"""User-supplied, configurable caption tracks and lyric group readers."""
from dataclasses import dataclass, asdict
import json
from pathlib import Path
import re


@dataclass(frozen=True)
class Track:
    id: str
    font: str = "Noto Sans"
    size: int = 40
    active: str = "F3F0EA"
    muted: str = "87919C"
    offset: int | None = None

    def __post_init__(self):
        if not isinstance(self.id,str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]*",self.id):
            raise ValueError("Track IDs must begin with a letter and contain letters, digits, _ or -")
        if not isinstance(self.font,str) or not self.font.strip() or any(c in self.font for c in "\\{}\r\n,"):
            raise ValueError(f"Invalid font name for {self.id}")
        if type(self.size) is not int or not 12 <= self.size <= 100:
            raise ValueError(f"Invalid font size for {self.id}")
        for c in (self.active,self.muted):
            if not isinstance(c,str) or not re.fullmatch(r"[0-9A-Fa-f]{6}",c):
                raise ValueError(f"Invalid RGB color for {self.id}")
        if self.offset is not None and (type(self.offset) is not int or not -120 <= self.offset <= 120):
            raise ValueError(f"Invalid row offset for {self.id}")


LEGACY_TRACKS = (
    Track("gurmukhi","Noto Sans Gurmukhi",54,"F4D692","87919C",-88),
    Track("devanagari","Noto Sans Devanagari",50,"F3F0EA","87919C",-22),
    Track("roman","Noto Sans",36,"CFDBE6","788592",38),
    Track("english","Noto Sans",34,"D4D9DF","788592",92),
)


def validate_tracks(tracks):
    if not 1 <= len(tracks) <= 6 or len({t.id for t in tracks}) != len(tracks):
        raise ValueError("Specify 1–6 distinct caption tracks")
    offsets=track_offsets(tracks)
    if any(a>=b for a,b in zip(offsets,offsets[1:])):
        raise ValueError("Track row offsets must be strictly increasing")
    if any(a.size/2+b.size/2>y-x+12 for x,y,a,b in zip(offsets,offsets[1:],tracks,tracks[1:])):
        raise ValueError("Caption rows may overlap; reduce font sizes or increase offsets")
    return tracks


def track_offsets(tracks):
    if all(t.offset is not None for t in tracks):
        return [t.offset for t in tracks]
    if any(t.offset is not None for t in tracks):
        raise ValueError("Either specify every offset or omit all offsets")
    n=len(tracks)
    step=min(66,220/max(1,n-1))
    return [round((j-(n-1)/2)*step) for j in range(n)]


def track_dicts(tracks):
    return [asdict(t) for t in tracks]


def _blocks(path):
    raw=Path(path).read_text(encoding="utf-8-sig").strip()
    if not raw:
        raise ValueError("Lyrics file is empty")
    return [g.splitlines() for g in re.split(r"\n\s*\n",raw)]


def _legacy(path):
    result=[]
    for index,lines in enumerate(_blocks(path),1):
        if len(lines)!=4:
            raise ValueError(f"Group {index}: expected four nonempty lines, got {len(lines)}")
        gur=[s for s in lines[:2] if any("\u0a00"<=c<="\u0a7f" for c in s)]
        dev=[s for s in lines[:2] if any("\u0900"<=c<="\u0954" for c in s)]
        if len(gur)!=1 or len(dev)!=1:
            raise ValueError(f"Group {index}: expected a Gurmukhi and a Devanagari line")
        result.append(dict(zip((t.id for t in LEGACY_TRACKS),[gur[0],dev[0],lines[2],lines[3]])))
    return result


def read_groups(path, tracks=LEGACY_TRACKS, lyrics_format="legacy-gurmukhi"):
    """Read ordered text blocks or keyed JSON; no words are invented or translated."""
    validate_tracks(tracks)
    ids=[t.id for t in tracks]
    if lyrics_format=="legacy-gurmukhi":
        if set(ids)!={t.id for t in LEGACY_TRACKS}:
            raise ValueError("The legacy reader requires the four original track IDs")
        rows=_legacy(path)
    elif lyrics_format=="blocks":
        rows=[]
        for i,lines in enumerate(_blocks(path),1):
            if len(lines)!=len(ids):
                raise ValueError(f"Group {i}: expected {len(ids)} lines, got {len(lines)}")
            rows.append(dict(zip(ids,lines)))
    elif lyrics_format=="json":
        rows=json.loads(Path(path).read_text(encoding="utf-8-sig"))
    else:
        raise ValueError("lyrics_format must be blocks, json or legacy-gurmukhi")
    if not isinstance(rows,list) or not rows:
        raise ValueError("Expected at least one lyric group")
    result=[]
    for i,row in enumerate(rows,1):
        if not isinstance(row,dict) or set(row)!=set(ids):
            raise ValueError(f"Group {i}: expected exactly the configured track IDs")
        if any(not isinstance(row[k],str) or not row[k].strip() or "\n" in row[k] or "\r" in row[k] for k in ids):
            raise ValueError(f"Group {i}: provide nonempty, single-line text for every track")
        result.append({k:row[k] for k in ids})
    return result
