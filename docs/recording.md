# Stage 4: guided recording studio

The local browser studio plays a supplied reference or a previously extracted
same-clock accompaniment, scrolls the multilingual lyrics, and saves microphone
takes separately with descriptive feedback. It makes no changes to the original
reference, pitch, tempo or sung notes. Playback volume is independent of capture.

## Launch the studio

Install the optional backend (Python 3.10+, FFmpeg/FFprobe, modern Chromium /
Chrome or Firefox, and appropriate local script fonts):

```bash
python -m pip install -e ".[audio]"
hobby-media-record --project examples/ik_onkar \
  --reference /path/to/reference.mp3 \
  --reference-timeline /path/to/reference_onsets.json \
  --accompaniment /path/to/extracted_accompaniment.wav \
  --session recordings/ik_onkar
```

Open **http://127.0.0.1:8765/** on the same machine. A microphone permission
prompt is expected when you start recording. Use a session directory outside
the tracked repository or under the ignored `recordings/` or `output/` directory.
The app is bound only to loopback; don't expose it to the public Internet.
Stop its local server with Ctrl+C.

For a first smoke test with the existing project audio as its reference
(and its own timeline, not a professional track):

```bash
hobby-media align --project examples/ik_onkar
hobby-media-record --project examples/ik_onkar --session recordings/practice
```

The reference timing JSON must be bound to the reference file by
`audio_sha256`, and contain ordered `cues` with `start` seconds and
`source_groups` IDs covering all project lyric groups. Optional `end`
seconds describe estimated sung boundaries; omit them if only onsets are
known. Optional lyric hash/text will be checked against the project.
For the synchronized lyrics display, each cue remains active until the next
onset. The professional alignment must be supplied or generated and reviewed
before launch; the amateur recording's cues must not be reused for a different
reference recording. See [audio workflow](audio.md) and [alignment](alignment.md).

The optional accompaniment must be extracted from the same reference with
the same time origin and duration. The studio checks duration and hashes,
not musical identity. Do not pass a stretched accompaniment.

## Recording

1. Listen to the reference or instrumental accompaniment. Toggle lyric scripts
   as desired. Change reference listening volume independently of microphone
   gain. Use headphones to avoid recording the reference through a speaker.
2. Press **Start recording**, grant microphone access and wait for the
   three-second countdown. The microphone recorder starts immediately before
   normal-speed playback. Sing along; the active lyric group follows the
   playback clock.
3. Press **Stop recording** after the final phrase. You may also stop early;
   partial attempts retain basic diagnostics but are not forced onto the full
   lyrics. The reference can finish before you stop.
4. Review the saved original audio, duration difference, average/peak levels,
   and estimated sound sections and pauses. Compare candidate timings when
   available. Make another attempt or choose the one you prefer.
5. Download an original browser recording or its lossless decoded WAV.
   Each attempt remains in its own folder, and the chosen take is recorded
   in `selected.json`. Choosing a take does not modify or delete any recording.

Browser microphone processing (automatic gain, noise suppression, echo
cancellation) is requested off by default. Browsers/devices can ignore these
requests; actual available boolean settings are stored. WAV decoding does not
undo any compression or hardware processing applied during capture. A browser
codec such as Opus may be lossy. There is no live vocal monitoring to avoid
feedback and additional latency. The app stores a local download recovery
option if an upload fails. It never downloads a song.

## Feedback and alignment

The basic, language-independent analysis measures sound energy and identifies
quiet gaps. A matching section count gives only a provisional sequential
phrase correspondence, not a verified lyric match. If counts differ,
the studio reports the mismatch rather than inventing phrase timings.
A partial take is not forced into the complete transcript. All metrics are
observations, not singing grades.

Optionally enable the existing pinned Punjabi/Gurmukhi CTC backend:

```bash
python scripts/download_punjabi_ctc.py models/punjabi_ctc
hobby-media-record --project examples/ik_onkar \
  --reference /path/to/reference.mp3 \
  --reference-timeline /path/to/reference_onsets.json \
  --accompaniment /path/to/extracted_accompaniment.wav \
  --session recordings/ik_onkar --model-dir models/punjabi_ctc \
  --analysis-tempo 2
```

The model is verified locally. Results appear asynchronously; the Linux
worker uses the offline network-restriction launcher. Only the analysis copy
uses the optional tempo parameter; recordings are not retimed. Low token
evidence is marked. The model was trained for speech, forced alignment is
experimental for singing, and the reference timings themselves may be
provisional. Listen and review instead of treating them as ground truth.
Without a model, or if inference fails, basic feedback remains available.

The app estimates microphone-to-reference offset from browser recorder and
playback events, which are **not sample-accurate**. Hardware, hearing aids,
Bluetooth and browser audio buffering can affect latency. An optional
manual timing correction in milliseconds affects only displayed comparisons.
A positive estimated phrase offset means the singer entered later than the
reference. Recording-duration differences include any tail after the
reference ends. The app does not infer pitch, note accuracy, or artistic
quality. There is no automatic ranking of takes.

## Session files

```
recordings/song/
  session.json
  selected.json                       # once a take is chosen
  takes/
    <unique-id>/
      recording.webm                  # original capture; container may vary
      recording.wav                   # decoded stereo PCM, or analysis.wav
      take.json                       # local metadata and diagnostic results
      ctc_candidate.json              # optional, provisional
      ctc.log                         # optional
```

The session manifest prevents accidental reuse with different reference
audio, lyrics, timings, or accompaniment. Keep this folder private and
back it up if needed. No audio is uploaded to an external service. A take
is limited to 15 minutes and 64 MiB of browser audio. Files are stored
without overwrite. Recorded WAVs use 44.1 kHz stereo float PCM for the
existing audio pipeline. A later stage can import the selected take and
reviewed alignment into fixed-track mixing and video production; selection
does not yet automatically render a video.
