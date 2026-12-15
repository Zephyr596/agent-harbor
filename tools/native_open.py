#!/usr/bin/python3 -I
"""Constrained xdg-open and optional in-container peer for native sessions."""
import os
import select
import socket
import subprocess
import sys
from urllib.parse import urlsplit

ENDPOINT = '/tmp/harbor-links.sock'
LIMIT = 8192
TARGETS = {'chrome': ('https', '/opt/google/chrome/chrome'),
           'claude': ('claude', '/usr/lib/claude-desktop/claude-desktop')}


def allowed(target, data):
    if not 0 < len(data) <= LIMIT or any(byte < 33 or byte > 126 or byte == 92 for byte in data):
        return False
    try:
        parts = urlsplit(data.decode('ascii'))
    except ValueError:
        return False
    return (parts.scheme == TARGETS[target][0] and parts.netloc == 'claude.ai'
            and parts.path.startswith('/') and not parts.path.startswith('//')
            and (target == 'chrome' or parts.path == '/oauth/callback'))


def deliver(target, data):
    if not allowed(target, data):
        return False
    try:
        result = subprocess.run([TARGETS[target][1], '--ozone-platform=x11', '--proxy-server=http://127.0.0.1:2080',
                                 data.decode('ascii')], timeout=8, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def request(url):
    data = url.encode('ascii')
    if not any(allowed(target, data) for target in TARGETS):
        return False
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(12)
        client.connect(ENDPOINT)
        client.sendall(data)
        client.shutdown(socket.SHUT_WR)
        return client.recv(1) == b'1'


def relay(app, listener, incoming, outgoing):
    peer = 'chrome' if app == 'claude' else 'claude'
    pending = None
    buffer = b''
    try:
        while True:
            readable, _, _ = select.select([incoming, listener], [], [], 12 if pending else None)
            if not readable:
                return
            if incoming in readable:
                chunk = os.read(incoming, LIMIT + 1)
                if not chunk:
                    return
                buffer += chunk
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    if len(line) > LIMIT:
                        return
                    if line in (b'0', b'1'):
                        if pending is None:
                            return
                        pending.sendall(line)
                        pending.close()
                        pending = None
                    else:
                        os.write(outgoing, b'1\n' if deliver(app, line) else b'0\n')
                if len(buffer) > LIMIT:
                    return
            if listener in readable:
                client, _ = listener.accept()
                if pending:
                    client.close()
                    continue
                client.settimeout(2)
                try:
                    with client.makefile('rb') as stream:
                        data = stream.read(LIMIT + 1)
                    if not allowed(peer, data):
                        client.close()
                        continue
                    pending = client
                    frame = data + b'\n'
                    if os.write(outgoing, frame) != len(frame):
                        return
                except OSError:
                    client.close()
                    return
    finally:
        if pending:
            pending.close()


def handshake(app, incoming, outgoing, status):
    local, remote = (b'C', b'A') if app == 'chrome' else (b'A', b'C')
    os.write(outgoing, local)
    if not select.select([incoming], [], [], 10)[0] or os.read(incoming, 1) != remote:
        raise ValueError('Link peer not confirmed')
    os.write(status, b'\x01')


def serve(app):
    os.umask(0o077)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(ENDPOINT)
        try:
            listener.listen(2)
            handshake(app, 0, 1, 2)
            relay(app, listener, 0, 1)
        finally:
            os.unlink(ENDPOINT)


if __name__ == '__main__':
    try:
        if len(sys.argv) == 3 and sys.argv[1] == '--relay' and sys.argv[2] in TARGETS:
            serve(sys.argv[2])
            sys.exit(0)
        if len(sys.argv) == 2 and request(sys.argv[1]):
            sys.exit(0)
    except (OSError, ValueError):
        pass
    sys.exit(1)
