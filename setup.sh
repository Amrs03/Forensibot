#!/usr/bin/env bash
# One-time setup for macOS / Linux. Needs Python 3.9 to 3.12 on PATH.
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
$PY -c 'import sys; assert (3,9) <= sys.version_info[:2] <= (3,12), "Python 3.9 to 3.12 required, found %s" % sys.version.split()[0]'
$PY -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements-dev.txt
[ -f .env ] || cp .env.example .env
.venv/bin/python -m forensibot synth samples
echo
echo "Setup done. Next: put your ANTHROPIC_API_KEY in .env, then run ./run_ui.sh (or ./run_demo.sh)."
echo "No API key? Text 0788802171 on WhatsApp to get one."
.venv/bin/python -m forensibot doctor || true
