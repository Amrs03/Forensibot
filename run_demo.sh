#!/usr/bin/env bash
# Runs the recommended first case in the terminal with the live model; you decide at the approval gate.
cd "$(dirname "$0")"
exec .venv/bin/python -m forensibot run samples/mixed_case "$@"
