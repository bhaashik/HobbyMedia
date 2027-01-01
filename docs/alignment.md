# Alignment review

The initial test is pause-guided, not forced alignment. There are 26 supplied
groups and 25 vocal regions. Groups 13–14 have been combined because the
expected location includes one uninterrupted acoustic phrase. This is a
sequence-based inference, not a verified transcription. Check that each current
caption corresponds to the actual words sung, including the short onset at
0.13 seconds and the combined phrase at 41.276–46.054 seconds.

Short silence gaps fragmented by breaths are merged with the surrounding
silence. The scrolling animation runs during these detected pauses, arriving at
the new highlighted phrase at its detected onset. Edit the JSON if any
boundaries or words need revision. The final cue is retained until video end.

No professional recording or added instrumental accompaniment is used.

## CTC pilot

Two CTC passes over the original recording and a pitch-preserving 2x analysis
copy used the same pinned Punjabi Wav2Vec2 checkpoint. Raw CTC intervals,
including token scores, are retained as candidate JSON. With a 0.25 s
tolerance, 22/26 original-speed and 26/26 accelerated-analysis candidate
intervals lie within their corresponding pause-derived regions. These
numbers measure agreement with the pause heuristic, not timing error against
human annotation. There is especially weak character evidence in some early
phrases and in the second half of the merged phrase.

Both passes place the start of group 14 near 43.44 seconds (43.442 and
43.446 respectively). The hybrid retains the outer pause boundaries and
splits the pair provisionally at 43.444 seconds. No other pause boundary is
changed. The Gurmukhi text is normalized for the CTC model only. Displayed text
and playback tempo are unchanged. At a boundary without a pause the caption
switch is immediate rather than anticipating the next words.

The offline launcher and disabled ORT telemetry keep the successful acoustic
inference process network-isolated. Model weights are acquired separately
from processing user media.
