#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.."
printf '将在已运行的工作空间内检查隔离，再通过代理访问 api.ipify.org，并测试直连 1.1.1.1:443 是否被阻止。\n'
printf '输入 CHECK 继续，其他输入取消：'
if read -r confirmation && [ "$confirmation" = CHECK ]; then
    exec python3 tools/mac_workspace.py check-egress "$@"
fi
printf '已取消。\n'
