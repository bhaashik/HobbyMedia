#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHONPATH=src python -m hobby_media.cli Ik-Onkar-10th-Attempt.mp3 ik-okar-lyrics.txt --title "Ik Onkar" --output output --first-start .13 --merge 13
