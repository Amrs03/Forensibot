#!/usr/bin/env bash
cd "$(dirname "$0")"
echo "Open http://127.0.0.1:8000 in your browser (Ctrl+C to stop)."
exec .venv/bin/python -m forensibot serve --port 8000
