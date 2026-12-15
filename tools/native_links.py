"""Connect verified ARM64 sessions without a network listener or shared profile."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import select
import socket
import subprocess
import time

import harbor
import native_session


def verified_ids():
    ids = {}
    for app in ('chrome', 'claude'):
        result = harbor.docker('inspect', '--format', '{{.Id}}', 'harbor-native-' + app)
        identity = result.stdout.strip()
        if result.returncode or not re.fullmatch('[a-f0-9]{64}', identity):
            raise ValueError('Missing session')
        if not native_session.check_session(app, expected_id=identity)['passed']:
            raise ValueError('Session not ready')
        ids[app] = identity
    return ids


def wait_ready(processes):
    pending = [process.stderr for process in processes]
    deadline = time.monotonic() + 15
    while pending:
        readable, _, _ = select.select(pending, [], [], max(0, deadline - time.monotonic()))
        if not readable:
            raise TimeoutError('Link peers not ready')
        for stream in readable:
            if os.read(stream.fileno(), 1) != b'\x01':
                raise ValueError('Link peer failed')
            pending.remove(stream)
    if any(process.poll() is not None for process in processes):
        raise ValueError('Link peer stopped')


def connect(ids, notify=False):
    chrome, claude = socket.socketpair()
    processes = []
    try:
        for app, endpoint in (('chrome', chrome), ('claude', claude)):
            command = ['sudo', '-n', 'docker', '--host=unix:///var/run/docker.sock', 'exec', '-i',
                       ids[app], '/usr/bin/xdg-open', '--relay', app]
            processes.append(subprocess.Popen(command, stdin=endpoint, stdout=endpoint, stderr=subprocess.PIPE,
                                              env={'PATH': os.environ['PATH'], 'HOME': str(Path.home())}))
        wait_ready(processes)
        if notify:
            os.write(1, b'\x01')
        while all(process.poll() is None for process in processes):
            time.sleep(0.25)
    finally:
        for endpoint in (chrome, claude):
            try:
                endpoint.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            endpoint.close()
        for process in processes:
            process.stderr.close()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
    return all(process.returncode == 0 for process in processes)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--notify-ready', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        with (native_session.ROOT / 'checksums.sha256').open() as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            if not connect(verified_ids(), args.notify_ready):
                parser.exit(1, 'Link relay ended. Check both sessions before reconnecting.\n')
    except KeyboardInterrupt:
        parser.exit(0)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError, harbor.Failure):
        parser.exit(1, 'Cannot connect links. Check both native sessions and permissions.\n')
