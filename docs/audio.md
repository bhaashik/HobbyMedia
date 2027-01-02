# Stage 3: accompaniment, timing and loudness

The audio tools process only recordings supplied by the user. They never fetch
music. Keep original inputs, alignments, model weights and generated tracks
separate; generated files should not be committed. No pitch correction or
musical time stretching is provided by default. A new recording guided by the
reference is preferable to drastic alteration.

## Installation

```bash
python -m pip install -e ".[audio]"
hobby-media-audio --help
```

FFmpeg is used for decoding and MP3 previews. Lossless 32-bit floating-point
WAV is recommended for intermediate/master files. These commands intentionally
refuse to overwrite existing output files.

## 3A: source separation

Download only the pinned public UVR-MDX-NET-Inst_3 model weights:

```bash
python scripts/download_instrumental_model.py models/uvr
python -m hobby_media.offline_exec hobby-media-audio separate reference.mp3 \
  --model models/uvr/UVR-MDX-NET-Inst_3.onnx \
  --accompaniment output/accompaniment.wav --vocals output/reference_vocals.wav \
  --report output/separation.json
```

The model hash is checked before ONNX CPU inference; the Linux offline launcher
denies network sockets during inference. The two estimated stems retain the
same stereo sample clock. Listen for residual vocals or missing instruments.
The reference is not modified. On non-Linux systems, omit the Linux-specific
launcher and run locally without network access.

## 3B/3C: compare and trim pauses

Produce an onset timeline for the reference with the existing CTC or imported
alignment workflow. Align the hobby recording independently, with cue ends.
Both JSON files must contain matching ordered `source_groups` arrays, a source
`audio_sha256`, and a `cues` array. Reference cues require `start` only;
hobby cues require both `start` and `end`. Pass the exact files those
timelines were created from (e.g., separated reference vocal stem, if aligned
against that stem). References may use grouped lyrics, but grouping must
match; do not fabricate timings where correspondence is unknown.

```bash
hobby-media-audio compare hobby.mp3 hobby_timeline.json \
  reference.mp3 reference_timeline.json --report output/comparison.json
hobby-media-audio trim-pauses hobby.mp3 hobby_timeline.json \
  reference.mp3 reference_timeline.json \
  --output output/shorter.wav --output-timeline output/shorter_timeline.json \
  --report output/quiet_cuts.json
```

The default trim removes only a continuous very quiet section per gap
(< -50 dBFS on 10 ms frames) outside cue bounds, retaining 250 ms gaps and
80 ms guards. A bounded least-squares solver selects feasible cuts to reduce
cumulative onset error, and the original audio samples in the sung cues are
verified unchanged before encoding. Brief fades at joins touch only quiet
portions. Breaths in a very quiet gap might be trimmed. The resulting
timeline contains updated cue times and the new audio hash. Original
alignment diagnostics remain with the original file. Review all edits.

## Fixed-source mix

```bash
hobby-media-audio mix output/shorter.wav output/accompaniment.wav \
  --relative-db -6 --match-reference-level reference.mp3 \
  --output output/mix.wav --preview output/mix.mp3 --report output/mix.json
```

The default backing RMS is 6 dB below vocal RMS (measured over each input,
not time-local or LUFS). Change `--relative-db` to taste. A common master
gain targets the reference RMS if specified, subject to a -1 dBFS sample-peak
ceiling. This is sample-peak protection, not a true-peak limiter.
Both tracks retain their full duration and native pitch/tempo, with
silence padding outside each track. An optional `--backing-offset` shifts
the start by a fixed number of seconds without removing samples.
No repeats, accompaniment alterations, local warp, note correction or
automatic decision that a mix is synchronized. If a vocal is substantially
late, the accompaniment may end first. Don't treat that preview as a final video.

For later video production, use the selected derived audio and its matching
updated timeline; when substituting an equal-length mix with zero vocal
offset, re-bind the reviewed cue timing to that mix using the project import
workflow. For integrated recording, the next stage is local microphone capture
with reference playback, latency calibration, independent takes and descriptive
phrase-level feedback. Choose a take before final mix and video.
