#!/bin/sh
# 仅为当前用户启动可自愈的临时服务，不更改开机设置。
set -eu
cd "$(dirname "$0")"
exec systemd-run --user --unit=linger --collect --working-directory="$PWD" \
  --property=Restart=on-failure --property=RestartSec=3 --property=UMask=0077 \
  --setenv="LINGER_PYTHON=${LINGER_PYTHON:-auto}" \
  --setenv="LINGER_CANARY=${LINGER_CANARY:-0}" \
  --setenv="LINGER_DATA=${LINGER_DATA:-$PWD/data}" --setenv="PORT=${PORT:-8765}" "$PWD/run.sh"
