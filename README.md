# HobbyMedia
A reusable Python package and CLI for making synchronized, multilingual lyric
videos from recordings and user-supplied lyrics. The recording is the master
clock; captions and future visual/audio layers use timestamps in its original
seconds.

## Quick start (v0.5)

Install Python 3.10+, FFmpeg with libass, FFprobe and appropriate Noto fonts,
then install the package from the repository:

```bash
python -m pip install -e .
hobby-media --help
```

### Reproduce the accepted Ik Onkar pilot

The example contains the previously reviewed hybrid timings, not additional
copies of the original recording or lyrics. It needs no model download.

```bash
hobby-media validate --project examples/ik_onkar
hobby-media align --project examples/ik_onkar
hobby-media render --project examples/ik_onkar
```

Output is written to `examples/ik_onkar/output/`. The master timeline is
`timeline.json`; the video is `ik_onkar.mp4`. To regenerate captions without
encoding video, add `--no-render` to the last command. To reuse the alignment,
run only `render`; `align` will not overwrite a timeline unless you request
`--force`.

### Start a different song

```bash
hobby-media init --project songs/my_song --title "My song" \
  --audio /path/to/recording.mp3 --lyrics /path/to/lyrics.txt \
  --tracks devanagari roman english
hobby-media validate --project songs/my_song
hobby-media align --project songs/my_song
hobby-media render --project songs/my_song
```

By default, every blank-line-separated lyric group contains one line for each
configured track, in that order. The `json` lyrics format also accepts keyed
tracks; use `--lyrics-format json` during initialization. Configure 1–6 tracks,
fonts, colors, single/scrolling mode, resolution, and alignment in
`project.json`. Edit or import timing candidates only after review.

See [project configuration and timeline](docs/projects.md) for details.
The original CLI and Punjabi CTC/hybrid workflows below remain available.
Forced alignment is presently implemented for Punjabi/Gurmukhi only; other
languages can use pause detection or independently supplied timings. Captions
are not automatic translations or transliterations. Synchronized visual backgrounds and an optional, non-destructive audio workflow are supported.



## Stage 4: guided recording studio

Record your own voice on a separate track while listening to a local reference
with synchronized multilingual lyrics, compare multiple attempts, and select
a preferred take. The browser app runs on loopback only and stores all recordings
locally; basic timing feedback is available without a forced-alignment model.

```bash
python -m pip install -e ".[audio]"
hobby-media-record --project examples/ik_onkar --session recordings/practice
```

Open http://127.0.0.1:8765/ after generating the project timeline with
`hobby-media align`. To use a professional reference and extracted backing,
provide their paths and **reference-specific** lyric timing.
See [recording studio setup](docs/recording.md).

## Stage 3: non-destructive accompaniment and recording diagnostics

Install the optional audio dependencies with `python -m pip install -e ".[audio]"`.
The `hobby-media-audio` commands separate a supplied recording locally, compare
reference lyric onsets, shorten verified quiet gaps and balance the original
stereo accompaniment with the hobby vocals. Pitch and tempo are not changed.
A diagnostic mismatch remains a mismatch; a preview mix does not imply
accurate synchronization. See [audio workflow](docs/audio.md).

## Stage 2: synchronized visual backgrounds

Use a separate visual manifest and a storyboard of local images or videos.
Scene changes may be anchored to the approved lyric groups or to explicit
timestamps. The recording is the only audible source, and subtitle timing is
unchanged.

```bash
hobby-media plan-visuals --project examples/ik_onkar
hobby-media validate --project examples/ik_onkar/project_visuals.json
hobby-media render --project examples/ik_onkar/project_visuals.json
```

Run the earlier alignment command first if the master timeline does not
exist. The example includes eight AI-generated symbolic background images.
See [visual storyboard format and workflow](docs/visuals.md).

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
Music accompaniment is intentionally not implemented.

Run tests: `PYTHONPATH=src python -m unittest discover -s tests -v`.

## Stage 1.1: experimental CTC forced alignment

The first pilot recording is Gurbani, not standard spoken Hindi. The
experimental backend uses a public Punjabi character-CTC Wav2Vec2 model
([ONNX export](https://huggingface.co/XDcobra/wav2vec2-large-xlsr-53-punjabi-ONNX),
Apache-2.0), with the revision and SHA-256 checksums pinned in the code. It
does not attempt to generate or transcribe missing lyrics. It uses the
supplied Gurmukhi text, normalizing only the input to the recognizer (including
expansion of ੴ), then maps scores back to the existing four representations.

The model is designed for speech, and singing is out of domain. CTC timestamps
mark token evidence rather than the whole duration of an elongated note. Do
not assume the CTC-only alignment is more accurate than pause boundaries.

Install the optional dependencies and download the model separately from
inference:

```bash
python -m pip install -e '.[ctc]'
python scripts/download_punjabi_ctc.py models/punjabi_ctc
```

The model is approximately 122 MB and inference can run on CPU. On Linux,
install libseccomp if missing (e.g. Ubuntu's `libseccomp2`) and use the
offline launcher below. It installs an inherited syscall filter that
denies IPv4/IPv6 and other socket creation and connection calls; the runtime's
telemetry switch is also disabled. Downloading the model is a separate
network-enabled step which never reads the recording.

```bash
python -m hobby_media.offline_exec python -m hobby_media.ctc \
  Ik-Onkar-10th-Attempt.mp3 ik-okar-lyrics.txt \
  --model-dir models/punjabi_ctc \
  --output output/ctc_1x.json --emissions output/ctc_1x.npz

python -m hobby_media.offline_exec python -m hobby_media.ctc \
  Ik-Onkar-10th-Attempt.mp3 ik-okar-lyrics.txt \
  --model-dir models/punjabi_ctc --analysis-tempo 2 \
  --output output/ctc_2x.json --emissions output/ctc_2x.npz
```

The optional 2x tempo setting is for the analysis copy only. Its timestamps
are mapped approximately to the original audio timeline. The rendered audio
is not sped up. Emissions are cached against the audio/model hashes and
analysis settings. All 26 original lyric groups get CTC candidates, including
the two previously combined groups. Diagnostics show token spans and
uncalibrated model scores, not probability of accurate timing.

To reproduce the pilot hybrid, first create the pause JSON using the Stage 1
command. Then compare the two CTC runs:

```bash
hobby-media-hybrid ik-okar-lyrics.txt \
  --pause output/ik_onkar.json \
  --ctc output/ctc_1x.json --ctc output/ctc_2x.json \
  --allow-provisional-splits --output output/hybrid.json

hobby-media Ik-Onkar-10th-Attempt.mp3 ik-okar-lyrics.txt \
  --title "Ik Onkar" --output output/hybrid \
  --alignment output/hybrid.json
```

The hybrid preserves existing pause onsets and ends where practical.
The candidate split within the continuous phrase is 43.444 s, from two
CTC runs whose internal start estimates differ by about 4 ms. This close
agreement is not independent validation; both runs use the same acoustic
model. Review the result by listening before accepting it. The option
`--allow-provisional-splits` explicitly allows these experimental breaks; the
program refuses inconsistent or out-of-order proposals.
For ordinary Hindi songs a suitable language-specific model or multilingual
alignment backend and input parser will need to be added.
