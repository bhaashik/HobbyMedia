# Song projects and shared timeline

Each song has a JSON manifest. Paths are relative to the manifest unless
absolute. The audio and lyrics are never rewritten. Store output separately;
the generated `output/` directories, model files and emission caches are
ignored by Git.

## Example manifest

```json
{
  "schema_version": 1,
  "title": "Example",
  "audio": "recording.mp3",
  "lyrics": "lyrics.txt",
  "lyrics_format": "blocks",
  "tracks": [
    {"id": "devanagari", "font": "Noto Sans Devanagari", "size": 44},
    {"id": "roman", "font": "Noto Sans", "size": 38},
    {"id": "english", "font": "Noto Sans", "size": 38}
  ],
  "alignment": {"method": "pause"},
  "timeline": "output/timeline.json",
  "output": "output",
  "output_name": "example",
  "render": {"mode": "scroll", "width": 1920, "height": 1080, "fps": 30}
}
```

The blocks format requires one supplied text line per configured track for
each group, with a blank line between groups. For example (sample text):

```text
नमस्ते
namaste
hello

फिर मिलेंगे
phir milenge
see you again
```

Alternatively, choose `lyrics_format: "json"` with an array of objects:

```json
[
  {"devanagari": "नमस्ते", "roman": "namaste", "english": "hello"},
  {"devanagari": "फिर मिलेंगे", "roman": "phir milenge", "english": "see you again"}
]
```

Track IDs are arbitrary labels (ASCII letter then letters, digits, underscores,
hyphen). A group must have nonempty single-line text for every track. Use
`legacy-gurmukhi` for the original four-representation file where the first
two scripts can occur in either order. Caption translation and transliteration
must be supplied, not inferred. For repeated lyrics, include the repetitions
in the performed order.

Track styling: `font` (installed font name), `size` (12–100, canvas-relative),
`active` and `muted` (six-digit RGB without #), optional `offset` in the
1080p reference layout. Supply offsets for all tracks or none; offsets must
increase from top to bottom. Install the appropriate Unicode fonts, check
right-to-left shaping and glyph coverage, and reduce font sizes or split long
lines when needed. There is no automatic line-fit or translation quality check.
Supported render modes: `scroll` or `single`. Supported 16:9 sizes:
1280×720, 1920×1080, 2560×1440, 3840×2160; fps: 24, 25, 30, 50, 60.

## Alignment backends

Set the manifest's `alignment` object to one of the following. Pause alone
infers lyric identity from order; singing may not have a pause per lyric.
All results require listening review, especially the speech-trained CTC model.

| Method | Options (besides method) |
| --- | --- |
| `pause` | `threshold` (-35 dB), `silence_duration` (.20 s), `merge_silences` (.18 s), `min_gap` (.30 s), `first_start` (0 s), `merge` (list of 1-based groups to combine with next) |
| `import` | `path`: JSON alignment with `cues` (see below), optionally duration/hashes |
| `punjabi_ctc` | `model_dir`: downloaded pinned Punjabi model; optional `emissions` (cache), `chunk` (12 s), `context` (1.5 s), `threads` (4), `analysis_tempo` (1.0). Requires a track named `gurmukhi`, optional dependencies and Linux network isolation. |
| `hybrid` | `pause`: pause-alignment JSON; `ctc_candidates`: array of at least two CTC alignment JSON paths, `allow_provisional_splits` (false by default) |

See the README for model acquisition and independent candidate generation.
The hybrid backend is currently designed for the Punjabi CTC pilot; it
requires review before acceptance. For new CTC languages, implement and test
a backend that produces the cue schema. The generic pause/import/render
pipeline does not require NumPy or ONNX Runtime.

## Timeline and manual edits

The alignment command writes `timeline.json` with schema version 1,
`timebase: "seconds"`, audio/source SHA-256 hashes, original audio duration,
track IDs, method provenance and diagnostics (where supplied), and cues:

```json
{"cues": [
  {"start": 0.12, "end": 1.50, "source_groups": [1], "method": "reviewed"},
  {"start": 1.75, "end": 3.00, "source_groups": [2], "method": "reviewed"}
]}
```

This abbreviated form is also accepted as an import candidate. The project
reconstructs the displayed text from the supplied lyrics, validates any text
in the candidate, checks all groups exactly once, bounds/ordering/non-overlap,
and binds the result to the source audio and lyrics. A combined cue may contain
multiple consecutive source group IDs. Timing edits are in original audio
seconds, even when a separate acoustic analysis copy was sped up.

Run `hobby-media align --project <path>` once. Listen to a preview; revise
the candidate or master timeline's timestamps as necessary without changing
text or source hashes. `validate` verifies the manifest, lyrics and existing
timeline, and `render` reuses that timeline. An altered source file invalidates
the timeline. Change the candidate and use `align --force` only to explicitly
replace an existing alignment. Keep a backup of manually reviewed timings.

## Package modules

- `lyrics.py`: track configuration and supplied text parsing.
- `alignment.py`: audio duration, pause detection / lyric sequence alignment.
- `ctc.py`, `hybrid.py`: experimental Punjabi acoustic and hybrid backends.
- `timeline.py`: validated cue schema and source fingerprints.
- `project.py`: reusable project configuration and workflow.
- `captions.py`: ASS scrolling and single-line modes; SRT/LRC/JSON exports.
- `rendering.py`: FFmpeg video renderer.
- `cli.py`: new project commands and original CLI compatibility.

Python applications can call `load_project`, `create_alignment`,
`load_timeline`, and `render_project` in `hobby_media.project`.
The shared timeline is the basis for adding independent timed scene and audio
tracks later, without recomputing the approved caption timing. No background
asset search or visual/audio layers are included yet.
