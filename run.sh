#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
exec .venv/bin/python -m uvicorn app:create_app --factory --host 127.0.0.1 --port "${PORT:-8765}" --no-access-log
