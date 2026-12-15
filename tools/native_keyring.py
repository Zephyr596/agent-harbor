"""Start a private Secret Service before replacing PID 1 with Claude."""
import os
from pathlib import Path
import subprocess
import sys
import time

RUNTIME = '/tmp/harbor-session'
BUS = 'unix:path=' + RUNTIME + '/bus'
LIBRARY = '/opt/harbor-keyring'
LAUNCHER = '/opt/harbor-keyring.py'
CLAUDE = '/usr/lib/claude-desktop/claude-desktop'
STORE = '--password-store=gnome-libsecret'


def unlocked():
    result = subprocess.run(['/usr/bin/gdbus', 'call', '--session', '--dest', 'org.freedesktop.secrets',
                             '--object-path', '/org/freedesktop/secrets/aliases/default', '--method',
                             'org.freedesktop.DBus.Properties.Get', 'org.freedesktop.Secret.Collection', 'Locked'],
                            capture_output=True, stdin=subprocess.DEVNULL, timeout=3)
    return result.returncode == 0 and result.stdout.strip() == b'(<false>,)'


def start(password):
    if not password.strip() or len(password) > 1024 or any(char in password for char in (b'\0', b'\n', b'\r')):
        raise ValueError('Invalid keyring input')
    os.umask(0o077)
    Path(RUNTIME).mkdir(mode=0o700)
    subprocess.run(['/usr/bin/dbus-daemon', '--session', '--address=' + BUS, '--fork'],
                   stdin=subprocess.DEVNULL, check=True, timeout=5)
    subprocess.run([LIBRARY + '/gnome-keyring-daemon', '--unlock', '--components=secrets',
                    '--control-directory=' + RUNTIME + '/keyring'], input=password, check=True, timeout=10,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for attempt in range(20):
        if unlocked():
            return
        time.sleep(0.1)
    raise ValueError('Keyring locked')


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['--check']:
            sys.exit(0 if unlocked() else 1)
        if os.getpid() != 1 or sys.argv[1:3] != [CLAUDE, STORE]:
            sys.exit(1)
        start(sys.stdin.buffer.read(1025))
        os.execv(CLAUDE, sys.argv[1:])
    except (ValueError, OSError, subprocess.SubprocessError):
        sys.exit(78)
