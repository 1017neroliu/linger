#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
case "${LINGER_PYTHON:-auto}" in
  auto) python=.venv/bin/python; if [ -x .venv313/bin/python ]; then python=.venv313/bin/python; fi ;;
  3.13) python=.venv313/bin/python ;;
  legacy) python=.venv/bin/python ;;
  *) echo 'LINGER_PYTHON 仅支持 auto、3.13 或 legacy' >&2; exit 2 ;;
esac
mkdir -p reports
file="reports/$(date +%Y%m%d-%H%M%S).log"
trap 'result=$?; echo "exit=$result" >>"$file"; tail -n 20 "$file"; echo "$file"' EXIT
"$python" -m pytest -q --junitxml="${file%.log}.xml" >"$file" 2>&1
"$python" -m pip check >>"$file" 2>&1
ruff check ./*.py tests/*.py >>"$file" 2>&1
node tests/browser.cjs >>"$file" 2>&1
node tests/portrait.cjs >>"$file" 2>&1
PYTHONPATH=. "$python" tests/stream_browser.py >>"$file" 2>&1
if [ "${1:-}" = --start ]; then ./service.sh; fi
