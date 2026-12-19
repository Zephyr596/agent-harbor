"""Short-lived, offline Webtop preview inside a dedicated, verified guest."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import socket
import ssl
import stat
import subprocess
import tempfile
import time

import offline
import prepare
import verify


def compose(root, *args, timeout=120):
    return subprocess.run(['/usr/bin/docker', '--host=unix:///run/docker.sock', 'compose', '--env-file', '.env',
                           '-f', 'compose.yaml', *args], cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                          env={'HOME': '/nonexistent', 'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'},
                          timeout=min(timeout, 300), check=True)


def certificate():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection(('127.0.0.1', 3001), timeout=5) as connection:
        with context.wrap_socket(connection) as session:
            return hashlib.sha256(session.getpeercert(binary_form=True)).hexdigest()


def desktop_ready(root, run, workspace=None):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        result = run('exec', '-u', 'abc', 'sandbox-webtop', '/usr/bin/python3',
                     '/opt/agent-harbor/notifications/manage.py', 'status', timeout=10)
        if not result.returncode and json.loads(result.stdout).get('desktop_ready') is True:
            checks = {}
            verify.runtime(root, checks, False, local_engine=True, workspace=workspace)
            if not checks.get('desktop_https') or not all(checks.values()):
                raise ValueError('Local isolation checks failed')
            return certificate()
        time.sleep(2)
    raise TimeoutError('Desktop not ready')


def interaction_trial(root, stream):
    identifier = secrets.token_hex(8)
    script = (root / 'tools/desktop_fixture.py').read_text(encoding='utf-8')
    command = ['/usr/bin/docker', '--host=unix:///run/docker.sock', 'exec', '-i', '-u', 'abc', 'sandbox-webtop',
               '/usr/bin/python3', '-I', '-B', '-c', script, identifier, '--interactive']

    def expect(pipe, message, timeout):
        if not select.select([pipe], [], [], timeout)[0] or pipe.readline(64) != message:
            raise ValueError('Unexpected browser trial event')

    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          cwd='/', env={'HOME': '/nonexistent', 'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}) as fixture:
        try:
            expect(fixture.stdout, b'ready\n', 15)
            print(identifier, flush=True)
            expect(stream, b'uploaded\n', 90)
            fixture.stdin.write(b'start\n')
            fixture.stdin.flush()
            expect(fixture.stdout, b'started\n', 10)
            print('disconnect', flush=True)
            expect(stream, b'disconnected\n', 15)
            fixture.stdin.write(b'disconnected\n')
            fixture.stdin.flush()
            expect(fixture.stdout, b'processed\n', 10)
            if fixture.wait(timeout=5):
                raise ValueError('Desktop fixture failed')
            print('reconnect', flush=True)
            expect(stream, b'verified\n', 70)
        finally:
            if fixture.poll() is None:
                fixture.terminate()


def chrome_trial(root, run, *, workspace=None, resume=False, installed=None):
    spec = json.loads((root / 'apps.lock.json').read_bytes())['chrome']
    digest = spec['layer_digest'].removeprefix('sha256:')
    if spec['architecture'] != 'amd64' or not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('Unexpected Chrome layer')
    runner = ('-u', 'abc', 'sandbox-webtop', '/usr/bin/python3')
    manager = '/opt/agent-harbor/notifications/manage.py'
    if not resume:
        layer = offline.verified(root / 'images', digest, digest)
        if layer.stat().st_size != spec['layer_size']:
            raise ValueError('Unexpected Chrome size')
        expected = {'.local/lib/sandbox/install-proot-app.py': offline.digest(root / 'tools/install-proot-app.py'),
                    '.local/share/sandbox/apps.lock.json': offline.digest(root / 'apps.lock.json')}
        with layer.open('rb') as source:
            run('exec', '-i', *runner, manager, 'install-chrome', json.dumps(expected), '--offline-stdin',
                stdin=source, timeout=300).check_returncode()

    def status(*, starting=False):
        result = run('exec', *runner, manager, 'status', timeout=10)
        result.check_returncode()
        desktop = json.loads(result.stdout)
        if starting and desktop['busy'] is True:
            return None
        app = desktop['apps']['chrome']
        if (desktop['desktop_ready'] is not True or desktop['busy'] is not False or app['installed'] is not True
                or app['version'] != spec['observed_package_version']
                or not all(verify.chrome_files(root, spec, workspace=workspace).values())):
            raise ValueError('Unverified Chrome installation')
        return app

    initial = status()
    if installed is not None:
        installed()
    if initial['running'] is not False or initial['first_run'] is not False:
        raise ValueError('Unexpected existing window')
    launch = "import sys; sys.path.insert(0, '/opt/agent-harbor/notifications'); import controls; controls.start('open-browser')"
    run('exec', *runner, '-I', '-B', '-c', launch, timeout=10).check_returncode()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        time.sleep(2)
        app = status(starting=True)
        if app is None:
            continue
        if app['first_run'] is True:
            return 'awaiting_consent'
        if app['first_run'] is False and app['running'] is True:
            return 'window'
    raise TimeoutError('Chrome window not detected')


def check_egress(root, workspace, settings):
    checks = {}
    verify.runtime(root, checks, False, local_engine=True, workspace=workspace, egress_only=True)
    required = verify.egress_required(settings)
    if not all(checks.values()) or not all(checks.get(key) is True for key in required):
        raise ValueError('Unverified egress')


def base_files(folder, values, architecture):
    images, _, packages = offline.pins(architecture)
    _, files = offline.validate(folder, values, architecture)
    for key, _ in images.values():
        name = values[key].split('@sha256:')[1]
        files[name] = folder / name
    for name in packages:
        files[name] = folder / name
    return files


def cache_base(root, home, architecture, action):
    if action not in ('save', 'reuse'):
        raise ValueError('Unknown cache mode')
    values = prepare.read_env(root / '.env.example')
    images = root / 'images'
    packages = offline.pins(architecture)[2]
    cache = home / ('.agent-harbor-base-' + architecture)
    if action == 'save' and not cache.exists() and not cache.is_symlink():
        with ExitStack() as aliases:
            for name, digest in packages.items():
                alias = images / name
                os.link(images / digest, alias, follow_symlinks=False)
                aliases.callback(alias.unlink)
            sources = base_files(images, values, architecture)
            with tempfile.TemporaryDirectory(dir=home, prefix='.harbor-base-') as directory:
                stage = Path(directory) / 'base'
                stage.mkdir(mode=0o700)
                for name, source in sources.items():
                    os.link(source, stage / name, follow_symlinks=False)
                if cache.exists() or cache.is_symlink():
                    raise ValueError('Cache appeared during preparation')
                stage.rename(cache)
        return
    info = cache.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
            or cache.is_mount() or info.st_dev != home.stat().st_dev):
        raise ValueError('Unsafe base cache')
    contents = set(cache.iterdir())
    for source in contents:
        info = source.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_nlink != 1 or source.is_mount()):
            raise ValueError('Unsafe cached file')
    sources = base_files(cache, values, architecture)
    if contents != set(sources.values()):
        raise ValueError('Unexpected cache contents')
    if action == 'reuse':
        for name, source in sources.items():
            os.link(source, images / packages.get(name, name), follow_symlinks=False)


def preview(root, architecture, run, docker, seconds, stream=None, *, chrome=False, workspace=None, ready=None,
            settings=None, resume=False):
    if settings is not None and (workspace is None or architecture != 'amd64'):
        raise ValueError('Unexpected connected mode')
    if chrome and (architecture != 'amd64' or stream is not None or seconds != 20):
        raise ValueError('Unexpected Chrome mode')
    durations = (180,) if stream is not None else (20, 120)
    if workspace is not None:
        if stream is None or chrome or not callable(ready):
            raise ValueError('Expected managed session')
        durations = (None,)
    if verify.ROOT != root or seconds not in durations:
        raise ValueError('Unexpected preview')
    values = prepare.read_env(root / '.env.example')
    values.update(SANDBOX_UID=str(os.getuid()), SANDBOX_GID=str(os.getgid()))
    if settings is None:
        values.update(EGRESS_MODE='shadowsocks', EGRESS_SERVER_IP='127.0.0.1', DNS_UPSTREAM_IP='192.0.2.11',
                      SS_PASSWORD='AAAAAAAAAAAAAAAAAAAAAA==')
    else:
        # Settings without EGRESS_MODE come from before direct mode and mean shadowsocks.
        values.update({'EGRESS_MODE': 'shadowsocks'} | settings)
    with (root / '.env').open('x') as output:
        output.writelines(f'{key}={value}\n' for key, value in values.items())
    if workspace is None:
        prepare.prepare(root)
    else:
        data = workspace / 'webtop-data'
        prepare.prepare(root, config_only=data.exists(), data=data)
        for name in ('svc-de-run', 'svc-selkies-run', 'svc-pulseaudio-run'):
            (root / 'desktop' / name).chmod(0o755)
        (root / 'firewall/start.sh').chmod(0o755)
    (root / '.harbor').mkdir(mode=0o700)
    images = root / 'images'
    for name, digest in offline.pins(architecture)[2].items():
        (images / digest).rename(images / name)
    networks = set(docker('network', 'ls', '-q', '--no-trunc').splitlines())
    if (docker('network', 'ls', '-q', '--filter', 'label=com.docker.compose.project=browser-sandbox')
            or docker('ps', '-aq') or docker('image', 'ls', '-aq')):
        raise ValueError('Expected empty engine')
    with ExitStack() as cleanup:
        if workspace is not None:
            print('images', flush=True)
        tags = offline.load_images(root, images, values, run, lambda step: None, architecture)
        cleanup.callback(docker, 'image', 'rm', *tags.values())
        cleanup.callback(compose, root, 'down', '--volumes', '--timeout', '10')
        if workspace is not None:
            print('isolation', flush=True)
        offline.start_local(root, tags, lambda *args, **kwargs: compose(root, *args, **kwargs),
                            lambda step: None, architecture, temporary=True, workspace=workspace)
        containers = json.loads(docker('inspect', *['sandbox-' + name for name in verify.SERVICES]))
        checks = verify.container_checks(root, values, containers, workspace=workspace)
        if not verify.native_restart_disabled(containers) or not all(checks.values()):
            raise ValueError('Unexpected runtime policy')
        fingerprint = desktop_ready(root, run, workspace)
        state = None
        if chrome or settings is not None:
            if settings is not None:
                print('chrome', flush=True)

            def installed():
                ready()
                print('egress', flush=True)
                check_egress(root, workspace, settings)
                print('window', flush=True)

            state = chrome_trial(root, run, workspace=workspace, resume=resume,
                                 installed=installed if settings is not None else None)
            if desktop_ready(root, run, workspace) != fingerprint:
                raise ValueError('Desktop changed during Chrome test')
        elif workspace is not None:
            ready()
        if workspace is not None:
            print('https', flush=True)
        print(json.dumps({'certificate': fingerprint}), flush=True)
        if workspace is not None:
            signal.alarm(0)
            if stream.readline(16) != b'stop\n':
                raise ValueError('Unconfirmed session stop')
        elif stream is None:
            time.sleep(seconds)
        else:
            interaction_trial(root, stream)
    if (docker('ps', '-aq') or docker('image', 'ls', '-aq')
            or networks != set(docker('network', 'ls', '-q', '--no-trunc').splitlines())):
        raise ValueError('Preview cleanup incomplete')
    return state
