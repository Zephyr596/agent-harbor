#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.."
if [ "$#" -eq 0 ]; then
    set -- dashboard
fi
if [ "$1" = dashboard ] && [ "$(uname -s)" = Darwin ]; then
    if ! python3 -I -B -c 'import platform, sys; sys.exit(sys.version_info < (3, 10) or platform.machine() != "arm64")'; then
        /usr/bin/osascript -e 'display alert "Agent Harbor" message "This requires an Apple Silicon Mac and native ARM64 Python 3.10 or later. Check the Python version and architecture, then open again."'
        exit 78
    fi
fi
exec python3 -B tools/mac_workspace.py "$@"
