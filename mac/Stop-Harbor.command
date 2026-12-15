#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.."
printf '请先保存工作并退出应用和启动器。输入 STOP 停止专用客机并保留资料：'
read -r confirmation
if [ "$confirmation" = STOP ]; then
    exec python3 tools/mac_workspace.py stop "$@"
fi
printf '已取消。\n'
