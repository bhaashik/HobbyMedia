# HobbyMedia
Initially for syncing (song) audio with captions from two different files. Then adding music in sync. Things like this.

## Stage 1: caption-only video

The prototype detects pauses in a solo vocal recording with FFmpeg and maps the
resulting phrases to the supplied lyric groups in order. It does **not** use ASR
or verify the identity of the words in each phrase. Review with the recording
before calling the timing final.

Requirements: Python 3.10+, FFmpeg with libass, FFprobe, and the Noto Sans,
Noto Sans Gurmukhi and Noto Sans Devanagari fonts. On Ubuntu these fonts are
available in the `fonts-noto-core` package.

Install: `python -m pip install -e .`. Alternatively use `PYTHONPATH=src python -m hobby_media.cli` without installation.

### Input and example

The UTF-8 lyrics file has four nonempty lines per group, separated by a blank
line: Gurmukhi, Devanagari, Roman transliteration, English translation. The first
two may appear in either order. Text is supplied by the user, not fetched.

For the initial recording:

```bash
hobby-media Ik-Onkar-10th-Attempt.mp3 ik-okar-lyrics.txt \
  --title "Ik Onkar" --output output --first-start 0.13 --merge 13
```

`--merge 13` combines supplied groups 13 and 14 because the recording has
25 detected acoustic phrases for 26 lyric groups; the estimated joint phrase
runs from 41.276 to 46.054 seconds. Its internal boundary is not verified.
The first onset has been estimated as 0.13 seconds. The remaining boundaries
come from detected pauses. The source text is not corrected; the two scripts
are displayed in a consistent order.

Files: MP4 (1080p, H.264 and AAC), ASS (scrolling subtitles), SRT, LRC and JSON.
All timestamps refer to the existing amateur audio. AAC encoding is for MP4
compatibility; no audio pitch, speed, or volume processing is performed.

To refine timing, edit the JSON cues (start/end seconds), then run:

```bash
hobby-media Ik-Onkar-10th-Attempt.mp3 ik-okar-lyrics.txt \
  --title "Ik Onkar" --output output --alignment output/ik_onkar.json
```

Use a separate output directory for `--single` (one group at a time).
`--no-render` creates only editable caption files. `--threshold` and
`--min-gap` adjust silence sensitivity. If the detected phrase count does not
match, the program stops rather than guessing where unverified lines occur.
For different songs, listen and review cue count and order before merging.
Stage 2, music accompaniment, is intentionally not implemented.

Run tests: `PYTHONPATH=src python -m unittest discover -s tests -v`.
