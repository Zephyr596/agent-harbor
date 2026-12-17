#!/bin/sh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/../Resources/project"
mac/Harbor.command dashboard </dev/null >/dev/null 2>&1 || {
    if [ "$?" -eq 78 ]; then exit 78; fi
    /usr/bin/osascript -e 'display alert "Agent Harbor" message "Cancelled or not finished. Check workspace status, requirements and the offline bundle first. Do not create again or delete data."'
    exit 1
}
