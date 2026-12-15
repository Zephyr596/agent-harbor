"""Networkless synthetic peer checks for the disposable ARM64 engine lab."""
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

import harbor
import native_open
import native_session


BRIDGE = '''import native_links, sys
try:
    success = native_links.connect(dict(chrome=sys.argv[1], claude=sys.argv[2]), notify=True)
    sys.exit(0 if success else 1)
except KeyboardInterrupt:
    sys.exit(0)
'''
RECEIVER = '''#!/usr/bin/python3 -I
import json, os, sys
with open('/tmp/received.new', 'x') as output:
    json.dump(sys.argv[1:], output)
os.replace('/tmp/received.new', '/tmp/received')
'''


def arguments(app, image, receiver):
    mounts = native_session.link_files(app) | {native_open.TARGETS[app][1]: receiver}
    options = ['create', '--pull=never', '--network=none', '--read-only', '--cap-drop=ALL',
               '--security-opt=no-new-privileges:true', '--security-opt=seccomp=' + str(native_session.PROFILE),
               '--user', f'{os.getuid()}:{os.getgid()}', '--tmpfs=/tmp:rw,nosuid,nodev,noexec,mode=1777',
               '--pids-limit=64', '--env=HOME=/tmp', '--entrypoint=/bin/sleep']
    for target, source in mounts.items():
        if ',' in str(source):
            raise ValueError('Unsupported mount path')
        options.extend(['--mount', f'type=bind,src={source},dst={target},readonly'])
    return [*options, image, 'infinity']


def check_delivery(docker, source, target, opener, url):
    docker('exec', source, *opener, url)
    for attempt in range(20):
        if not harbor.docker('exec', target, 'test', '-f', '/tmp/received').returncode:
            break
        time.sleep(0.1)
    received = json.loads(docker('exec', target, 'cat', '/tmp/received'))
    if received != ['--ozone-platform=x11', '--proxy-server=' + native_session.PROXY, url]:
        raise ValueError('Unexpected receiver arguments')
    docker('exec', target, 'rm', '/tmp/received')


def run(image, folder, cleanup, docker):
    receiver = folder / 'receiver'
    receiver.write_text(RECEIVER)
    receiver.chmod(0o500)
    ids = {}
    for app in ('chrome', 'claude'):
        identity = docker(*arguments(app, image, receiver))
        cleanup.callback(docker, 'rm', '-fv', identity)
        docker('start', identity)
        ids[app] = identity
    command = [sys.executable, '-B', '-c', BRIDGE, ids['chrome'], ids['claude']]
    for opener in (['xdg-open'], ['gio', 'open']):
        with subprocess.Popen(command, cwd=Path(__file__).resolve().parent, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE) as bridge:
            try:
                if not select.select([bridge.stdout], [], [], 20)[0] or bridge.stdout.read(1) != b'\x01':
                    raise ValueError('Missing two-peer readiness')
                for source, target, url in [('claude', 'chrome', 'https://claude.ai/login?test=a%26b&other=two'),
                                            ('chrome', 'claude', 'claude://claude.ai/oauth/callback?test=a%3Db&other=two')]:
                    check_delivery(docker, ids[source], ids[target], opener, url)
                    if not harbor.docker('exec', ids[target], 'xdg-open', url).returncode:
                        raise ValueError('Wrong direction accepted')
                print(opener[0], 'two-peer handshake and delivery passed', flush=True)
            finally:
                if bridge.poll() is None:
                    bridge.send_signal(signal.SIGINT)
                try:
                    bridge.wait(timeout=40)
                except subprocess.TimeoutExpired:
                    bridge.kill()
                    raise
        if bridge.returncode:
            raise ValueError('Unexpected bridge failure')
        for identity in ids.values():
            docker('exec', identity, 'test', '!', '-e', native_open.ENDPOINT)
            docker('exec', identity, 'test', '!', '-e', '/tmp/received')
        print(opener[0], 'disconnected and cleaned', flush=True)
