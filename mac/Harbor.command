#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.."
if [ "$#" -eq 0 ]; then
    set -- dashboard
fi
if [ "$1" = dashboard ] && [ "$(uname -s)" = Darwin ]; then
    if ! python3 -I -B -c 'import platform, sys; sys.exit(sys.version_info < (3, 10) or platform.machine() != "arm64")'; then
        /usr/bin/osascript -e 'display alert "Agent Harbor" message "本机实验需要 Apple Silicon Mac 和原生 ARM64 Python 3.10 或更高版本。请核对 Python 版本及架构后重新打开。"'
        exit 78
    fi
fi
exec python3 -B tools/mac_workspace.py "$@"
