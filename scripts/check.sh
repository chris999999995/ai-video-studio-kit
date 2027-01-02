#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-$(command -v python || command -v python3)}"
bash -n tools/capability-engine/bin/ce
bash -n tools/capability-engine/tests/smoke.sh
"$PYTHON" scripts/check_public.py
"$PYTHON" -m compileall -q feedback providers skills tools
"$PYTHON" -m unittest discover -s skills/content-review/scripts
"$PYTHON" -m unittest skills/video-prompt-compiler/scripts/test_compiler_v112.py
"$PYTHON" -m unittest tools/cn_douyin_kit/test_price_checks.py
"$PYTHON" -m unittest tools/longform-edit/test_longform_edit.py
PYTHONPATH=tools/capability-engine "$PYTHON" -m unittest discover -s tools/capability-engine/tests
"$PYTHON" -m unittest discover -s tests
