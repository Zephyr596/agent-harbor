#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/../Resources/project"
mac/Harbor.command dashboard </dev/null >/dev/null 2>&1 || {
    if [ "$?" -eq 78 ]; then exit 78; fi
    /usr/bin/osascript -e 'display alert "Agent Harbor" message "操作取消或未完成。请先核对工作空间状态、依赖与离线包，勿重复创建或删除资料。"'
    exit 1
}
