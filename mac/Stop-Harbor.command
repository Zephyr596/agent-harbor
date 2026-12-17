#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.."
printf 'Save your work and quit apps and the launcher first. Type STOP to stop the dedicated guest and keep data: '
read -r confirmation
if [ "$confirmation" = STOP ]; then
    exec python3 tools/mac_workspace.py stop "$@"
fi
printf 'Cancelled.\n'
