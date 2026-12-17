#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.."
printf 'Checks isolation inside the running workspace, then queries api.ipify.org through the proxy and tests that a direct connection to 1.1.1.1:443 is blocked.\n'
printf 'Type CHECK to continue, anything else cancels: '
if read -r confirmation && [ "$confirmation" = CHECK ]; then
    exec python3 tools/mac_workspace.py check-egress "$@"
fi
printf 'Cancelled.\n'
