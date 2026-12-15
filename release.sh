#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
mkdir -p reports
file="reports/$(date +%Y%m%d-%H%M%S).log"
trap 'result=$?; echo "exit=$result" >>"$file"; tail -n 20 "$file"; echo "$file"' EXIT
.venv/bin/python -m pytest -q --junitxml="${file%.log}.xml" >"$file" 2>&1
.venv/bin/pip check >>"$file" 2>&1
ruff check ./*.py tests/*.py >>"$file" 2>&1
node tests/browser.cjs >>"$file" 2>&1
node tests/portrait.cjs >>"$file" 2>&1
PYTHONPATH=. .venv/bin/python tests/stream_browser.py >>"$file" 2>&1
if [ "${1:-}" = --start ]; then ./service.sh; fi
