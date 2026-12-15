"""Opt-in browser acceptance on a connected disposable Mac workspace only."""
import argparse
import json
from pathlib import Path
import secrets
import select
import shlex
import subprocess
import tempfile

import mac_workspace as mac

TOOLS = Path(__file__).resolve().parent


def require(condition):
    if not condition:
        raise ValueError('Desktop trial precondition or observation failed')


def expect(process, message, timeout):
    require(select.select([process.stdout], [], [], timeout)[0] and process.stdout.readline(64) == message)


def check(state, port):
    require(state.resolve() == state and state.name == 'state' and state.parent.name.startswith('harbor-desktop.')
            and state.parent.parent in (Path(tempfile.gettempdir()).resolve(), Path('/private/tmp')))
    require(1024 <= port <= 65535 and state != mac.STATE)
    report = mac.execute(argparse.Namespace(action='diagnose', state_dir=state))
    require(report['busy'] and report['desktop'] == 'ready' and report['chrome'] == report['claude'] == 'absent')
    workspace = mac.Workspace(state, (state / 'profile').read_text())
    require(workspace.check())
    workspace.guest(mac.GUEST + 'test -S .harbor/native-panel/launch.sock && grep -qx EGRESS_SERVER_IP=192.0.2.10 .env '
                    '&& test ! -e native-data/chrome && test ! -e native-data/claude', timeout=15)
    certificate = workspace.guest('openssl s_client -connect 127.0.0.1:3001 </dev/null 2>/dev/null | openssl x509',
                                  capture_output=True, text=True, timeout=10).stdout.strip()
    require(certificate == mac.local_certificate(port))
    identifier = secrets.token_hex(8)
    script = shlex.quote((TOOLS / 'desktop_fixture.py').read_text())
    command = f'cd / && exec docker exec -i -u abc sandbox-webtop /usr/bin/python3 -I -B -c {script} {identifier}'
    with subprocess.Popen(workspace.ssh(command), env=workspace.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as fixture:
        try:
            expect(fixture, b'ready\n', 15)
            with subprocess.Popen(['node', TOOLS / 'check-desktop-browser.cjs'], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE) as browser:
                try:
                    settings = dict(port=port, identifier=identifier, certificate=certificate)
                    browser.stdin.write(json.dumps(settings).encode() + b'\n')
                    browser.stdin.flush()
                    expect(browser, b'uploaded\n', 80)
                    fixture.stdin.write(b'start\n')
                    fixture.stdin.flush()
                    expect(fixture, b'started\n', 10)
                    browser.stdin.write(b'disconnect\n')
                    browser.stdin.flush()
                    expect(browser, b'disconnected\n', 10)
                    require(not select.select([fixture.stdout], [], [], 0.5)[0])
                    expect(fixture, b'processed\n', 10)
                    require(certificate == mac.local_certificate(port))
                    browser.stdin.write(b'reconnect\n')
                    browser.stdin.close()
                    expect(browser, b'verified\n', 60)
                    require(browser.wait(timeout=10) == 0)
                finally:
                    if browser.poll() is None:
                        browser.terminate()
        finally:
            fixture.stdin.close()
            try:
                fixture.wait(timeout=5)
            except subprocess.TimeoutExpired:
                fixture.terminate()
        require(fixture.returncode == 0)
    print(json.dumps(dict(ime=True, toolbar_clipboard=True, upload=True, disconnected_processing=True,
                          reconnect=True, download=True, video_pixels=[[1280, 800], [2048, 1536]],
                          public_network='unchecked', login='unknown')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--disposable-state', type=Path, required=True)
    parser.add_argument('--port', type=int, default=33093)
    args = parser.parse_args()
    check(args.disposable_state, args.port)
