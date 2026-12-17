"""Allow the local ARM64 desktop to request two fixed, verified application launches."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import secrets
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import time

import harbor
import launch_result
import native_session
import offline

ROOT = native_session.ROOT
APPS = launch_result.APP_NAMES


class Panel:
    def __init__(self, folder, persistent, allow_links=False, mac_dialog=False, state=None):
        self.folder = folder
        self.persistent = persistent
        self.children = {}
        self.state = state
        self.failures = launch_result.read(state) if state else {}
        self.failed = set(self.failures)
        self.last_start = {}
        self.allow_links = allow_links
        self.links_ready = False
        self.mac_dialog = mac_dialog
        self.pending = None

    def outcome(self, app, reason):
        if reason:
            self.failed.add(app)
        else:
            self.failed.discard(app)
        if app in APPS:
            if reason:
                self.failures[app] = reason
            else:
                self.failures.pop(app, None)
            if self.state:
                launch_result.record(self.state, app, reason)

    def refresh(self):
        for app, child in list(self.children.items()):
            result = child.poll()
            if app == 'links':
                if result is not None:
                    self.links_ready = False
                    child.stdout.close()
                elif not self.links_ready and select.select([child.stdout], [], [], 0)[0]:
                    self.links_ready = os.read(child.stdout.fileno(), 1) == b'\x01'
            if result is not None:
                if app == 'claude' and self.pending:
                    child.stdin.close()
                    self.pending = None
                del self.children[app]
                self.outcome(app, launch_result.classify(result) if result else None)

    def handle(self, request):
        self.refresh()
        if request == b'status':
            links = 'disabled'
            if self.allow_links:
                links = 'failed' if 'links' in self.failed else 'idle'
                if 'links' in self.children:
                    links = 'active' if self.links_ready else 'connecting'
            report = {'persistent': self.persistent, 'active': sorted(set(self.children).intersection(APPS)),
                      'failed': sorted(self.failed.intersection(APPS)), 'links': links}
            if self.failures:
                report['failures'] = self.failures
            return json.dumps(report).encode()
        if request == b'disconnect' and 'links' in self.children:
            self.children['links'].send_signal(signal.SIGINT)
            return b'accepted'
        if request == b'links':
            if not self.allow_links or not all(app in self.children for app in APPS):
                return b'refused'
        elif request not in (b'chrome', b'claude'):
            return b'refused'
        app = request.decode('ascii')
        now = time.monotonic()
        if app in self.children or now - self.last_start.get(app, -10) < 5:
            return b'busy'
        self.last_start[app] = now
        mode = '--persistent-profile' if self.persistent else '--temporary-profile'
        command = [sys.executable, str(ROOT / 'tools/native_session.py'), app, '--offline', str(self.folder), mode]
        options = {}
        if app == 'links':
            command = [sys.executable, str(ROOT / 'tools/native_links.py'), '--notify-ready']
            options['stdout'] = subprocess.PIPE
        source = None if self.persistent and app == 'claude' else subprocess.DEVNULL
        if self.mac_dialog and source is None:
            self.pending = secrets.token_hex(16).encode()
            command.extend(['--dialog-id', self.pending.decode()])
            source = subprocess.PIPE
        try:
            self.children[app] = subprocess.Popen(command, cwd=ROOT, start_new_session=True,
                                                  stdin=source, **options)
        except OSError:
            if app == 'claude':
                self.pending = None
            self.outcome(app, 'launcher')
            return b'refused'
        self.outcome(app, None)
        return b'accepted'

    def launcher_message(self, line):
        if not line or not line.endswith(b'\n'):
            return False
        if line == b'stop\n':
            if not self.children:
                return False
            print('busy', flush=True)
            return True
        identifier, _, answer = line.partition(b' ')
        if self.mac_dialog and self.pending and identifier == self.pending:
            self.pending = None
            with self.children['claude'].stdin as stream:
                stream.write(answer)
        return True

    def serve(self, listener):
        listener.settimeout(1)
        exit_hint = 'disconnect in the launcher window (Ctrl+C in terminal mode)' if self.mac_dialog else 'press Ctrl+C to close the launcher'
        print('Native launcher connected. Open apps from the desktop panel; after quitting them, ' + exit_hint + '.', file=sys.stderr, flush=True)
        while True:
            try:
                self.refresh()
                if self.mac_dialog:
                    readable, _, _ = select.select([listener, sys.stdin], [], [], 1)
                    if sys.stdin in readable:
                        if not self.launcher_message(sys.stdin.buffer.readline(8300)):
                            return
                    if listener not in readable:
                        continue
                client, _ = listener.accept()
                with client:
                    client.settimeout(1)
                    _, uid, _ = struct.unpack('3i', client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if uid == os.getuid():
                        client.sendall(self.handle(client.recv(32)))
            except (TimeoutError, ConnectionError):
                continue
            except KeyboardInterrupt:
                self.refresh()
                if not self.children:
                    return
                print('Apps are still running. Save your work and quit the apps normally first.', flush=True)


def run(folder, persistent, allow_links, mac_dialog=False):
    if not folder.is_absolute() or folder.is_symlink() or not folder.is_dir():
        raise ValueError('Expected an absolute offline directory')
    if mac_dialog and (not persistent or sys.stdin.isatty() or sys.stdout.isatty()):
        raise ValueError('Private launcher pipe required')
    if persistent and not mac_dialog and not sys.stdin.isatty():
        raise ValueError('Interactive terminal required')
    with (ROOT / 'checksums.sha256').open() as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        native_session.workspace()
        directory = offline.panel_directory(ROOT)
        result = harbor.docker('inspect', 'sandbox-webtop')
        desktop, = json.loads(result.stdout)
        if result.returncode or not any(mount['Destination'] == '/run/harbor-panel' and mount['Source'] == str(directory)
                                        and mount['RW'] is False for mount in desktop['Mounts']):
            raise ValueError('Missing panel mount')
        with (ROOT / '.harbor/native-panel.lock').open('a') as exclusive, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
            fcntl.flock(exclusive, fcntl.LOCK_EX | fcntl.LOCK_NB)
            endpoint = directory / 'launch.sock'
            if endpoint.is_socket() and not endpoint.is_symlink() and endpoint.lstat().st_uid == os.getuid():
                endpoint.unlink()
            listener.bind(str(endpoint))
            try:
                endpoint.chmod(0o600)
                listener.listen(4)
                Panel(folder, persistent, allow_links, mac_dialog, ROOT / '.harbor').serve(listener)
            finally:
                if stat.S_ISSOCK(endpoint.lstat().st_mode):
                    endpoint.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--offline', required=True, type=Path)
    parser.add_argument('--mac-dialog', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--allow-links', action='store_true', help='Allow explicit requests for the experimental link relay')
    profiles = parser.add_mutually_exclusive_group(required=True)
    profiles.add_argument('--temporary-profile', action='store_true')
    profiles.add_argument('--persistent-profile', action='store_true')
    args = parser.parse_args()
    try:
        os.umask(0o077)
        run(args.offline, args.persistent_profile, args.allow_links, args.mac_dialog)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError, harbor.Failure):
        parser.exit(1, 'Cannot connect to the native launcher. Check the desktop version, guest permissions, the terminal and any existing launcher.\n')
