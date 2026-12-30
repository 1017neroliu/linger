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
if [ -f .venv/models/bge/model.onnx ] && [ "${LINGER_EMBED_DIR+x}" != x ]; then
  export LINGER_EMBED_DIR="$PWD/.venv/models/bge"
  export LINGER_EMBED_SHA256=d3d76dc52b701810355cec322e44995db70ddedc7db7d98562dd1ee495869672
fi
if [ "${LINGER_CANARY:-0}" = 1 ]; then
  exec "$python" -m pi_bridge.canary
fi
exec "$python" -m uvicorn app:create_app --factory --host 127.0.0.1 --port "${PORT:-8765}" --no-access-log
