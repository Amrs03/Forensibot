#!/usr/bin/env bash
# Watch the Pi from this computer, from any network: reads the cloud database (MONITOR_PG_URL in .env).
# Then open http://localhost:8090
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"
[ -f .env ] || { echo "Missing .env with MONITOR_PG_URL=postgresql://..."; exit 1; }
[ -d .venv ] || { uv venv --python 3.12 .venv && uv pip install --quiet --python .venv/bin/python -r requirements.txt; }
[ -d web/dist/web/browser ] || (cd web && NG_CLI_ANALYTICS=false npx ng build)
echo "Open http://localhost:${MONITOR_PORT:-8090}  (Ctrl+C to stop)"
MONITOR_PORT=${MONITOR_PORT:-8090} exec .venv/bin/python server/monitor.py
