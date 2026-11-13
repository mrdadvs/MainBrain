#!/usr/bin/env bash
set -euo pipefail
cd /home/mdv/mainbrain/apps/video_pipeline
source .venv/bin/activate
python characterize.py "$@"
