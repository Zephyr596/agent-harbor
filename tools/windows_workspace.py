"""Windows preparation and explicitly authorized, fixed-target WSL diagnostics."""
import argparse
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import platform
import queue
import re
import secrets
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

import bundle_check
import offline
import probe_host
import wsl_guest_probe
import wsl_image
import wsl_prepare

DISTRO = 'AgentHarbor-Lab'
GUEST = Path(__file__).with_name('wsl_guest_probe.py')
CHECKS = {'linux_x64', 'wsl2_kernel', 'ubuntu_24_04', 'regular_user', 'python_310', 'root_ext4',
          'no_shared_mounts_seen', 'no_windows_interop_seen', 'systemd', 'disk_10_gib', 'docker_cli',
          'docker_socket', 'curl'}
ENGINE_CHECKS = {'engine_linux_x64', 'guest_kernel_match', 'local_data_root', 'no_containers',
                 'seccomp_default', 'compose_version'}


def names(raw):
    encoding = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-16-le' if b'\0' in raw else 'utf-8-sig'
    return [line.strip() for line in raw.decode(encoding).splitlines() if line.strip()]


def query(executable, *arguments, source=b'', timeout=30):
    result = subprocess.run([str(executable), *arguments], input=source, capture_output=True, check=True,
                            timeout=timeout, cwd=executable.parent)
    if len(result.stdout) > 65536:
        raise ValueError('Unexpected output')
    return result.stdout


def import_guest(image, digest, parent):
    report = dict(schema=1, deployment=False, ok=False, next='stop', attempted=False)
    if platform.system() != 'Windows' or platform.machine().lower() not in ('amd64', 'x86_64'):
        return report | {'error': 'requires_windows_x64'}
    executable = probe_host.wsl_executable()
    if not executable:
        return report | {'error': 'wsl_missing'}
    target = parent / DISTRO
    failure = 'import_directory'
    try:
        if not wsl_image.local_path(parent) or not parent.is_dir() or os.path.lexists(target):
            return report | {'error': failure}
        failure = 'image_unconfirmed'
        if not wsl_image.local_path(image) or not image.is_file():
            return report | {'error': failure}
        if shutil.disk_usage(parent).free < 2 * image.stat().st_size + 10 * 1024**3:
            return report | {'error': 'import_space'}
        with tempfile.TemporaryDirectory(dir=parent, prefix='.harbor-import-') as temporary:
            archive = Path(temporary) / 'rootfs.tar'
            with archive.open('x+b') as snapshot:
                wsl_image.verify(image, digest, snapshot)
            failure = 'probe_incomplete'
            before = names(query(executable, '--list', '--quiet'))
            if any(name.casefold() == DISTRO.casefold() for name in before):
                return report | {'error': 'distro_exists'}
            failure = 'import_directory'
            if not wsl_image.local_path(parent):
                return report | {'error': failure}
            target.mkdir(mode=0o700)
            failure = 'import_unconfirmed'
            report['attempted'] = True
            query(executable, '--import', DISTRO, str(target), str(archive), '--version', '2', timeout=1200)
            after = names(query(executable, '--list', '--quiet'))
            if sorted(after) != sorted([*before, DISTRO]):
                return report | {'error': failure}
        return report | {'ok': True, 'registered': True, 'next': 'status'}
    except wsl_image.IMAGE_ERRORS + (subprocess.SubprocessError,):
        return report | {'error': failure}


def inspect_windows(guest=False, engine=False):
    report = dict(schema=1, deployment=False, guest='unchecked', engine_checked=False, next='stop')
    if platform.system() != 'Windows' or platform.machine().lower() not in ('amd64', 'x86_64'):
        return report | {'error': 'requires_windows_x64'}
    executable = probe_host.wsl_executable()
    if not executable:
        return report | {'error': 'wsl_missing'}
    try:
        distributions = names(query(executable, '--list', '--quiet'))
        if [name for name in distributions if name.casefold() == DISTRO.casefold()] != [DISTRO]:
            return report | {'error': 'dedicated_guest_missing'}
        running = names(query(executable, '--list', '--running', '--quiet'))
        matches = [name for name in running if name.casefold() == DISTRO.casefold()]
        if not matches:
            return report | {'guest': 'stopped'}
        if matches != [DISTRO]:
            return report | {'error': 'probe_incomplete'}
        report['guest'] = 'running'
        if not guest and not engine:
            return report | {'next': 'ask_before_probe'}
        raw = query(executable, '--distribution', DISTRO, '--cd', '/', '--exec', '/usr/bin/python3',
                    '-I', '-B', '-', *(['--engine'] if engine else []), source=GUEST.read_bytes())
        checks = json.loads(raw)
        if not isinstance(checks, dict) or any(type(value) is not bool for value in checks.values()):
            raise ValueError('Unexpected guest response')
        if engine and checks.keys() == CHECKS | ENGINE_CHECKS and all(checks[key] for key in CHECKS):
            return report | {'checks': checks, 'engine_checked': True,
                             'next': 'manual_validation' if all(checks.values()) else 'stop'}
        if checks.keys() != CHECKS:
            raise ValueError('Unexpected guest response')
        if engine and all(checks.values()):
            return report | {'checks': checks, 'error': 'engine_unconfirmed'}
        return report | {'checks': checks, 'next': 'ask_before_engine' if all(checks.values()) else 'stop'}
    except (ValueError, OSError, subprocess.SubprocessError):
        return report | {'error': 'probe_incomplete'}


def transfer(stream, files, architecture='amd64'):
    packages = offline.pins(architecture)[2]
    entries = [(packages.get(name, name), path.stat().st_size) for name, path in files.items()]
    stream.write(json.dumps(entries).encode() + b'\n')
    for path, (expected, size) in zip(files.values(), entries):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            raise ValueError('Unexpected file')
        with path.open('rb') as content:
            if not os.path.samestat(info, os.fstat(content.fileno())):
                raise ValueError('File changed')
            digest = hashlib.sha256()
            for block in iter(lambda: content.read(1024**2), b''):
                digest.update(block)
            if digest.hexdigest() != expected:
                raise ValueError('File changed')
            content.seek(0)
            remaining = size
            while remaining:
                block = content.read(min(remaining, 1024**2))
                if not block:
                    raise ValueError('Short file')
                stream.write(block)
                remaining -= len(block)
    return {'files': len(entries), 'bytes': sum(size for _, size in entries)}


def verify_loopback(process, port=3001, firewall=False):
    messages = queue.Queue()

    def read_ready():
        try:
            messages.put(process.stdout.readline(256))
        except OSError:
            messages.put(b'')

    threading.Thread(target=read_ready, daemon=True).start()
    line = messages.get(timeout=150 if firewall else 20)
    if firewall and line.strip() == b'engine_not_empty' and process.wait(timeout=5) == 0:
        return 'engine_not_empty'
    ready = json.loads(line)
    if (not isinstance(ready, dict) or ready.keys() != {'port', 'digest'} or ready['port'] != port
            or not isinstance(ready['digest'], str) or not re.fullmatch('[a-f0-9]{64}', ready['digest'])):
        raise ValueError('Invalid readiness message')
    deadline = time.monotonic() + 6
    while True:
        try:
            connection = socket.create_connection(('127.0.0.1', port), timeout=2)
            break
        except ConnectionRefusedError:
            if process.poll() is not None or time.monotonic() >= deadline:
                raise
            time.sleep(0.2)
    with connection:
        marker = bytearray()
        while len(marker) < 32:
            connection.settimeout(max(0.01, deadline - time.monotonic()))
            block = connection.recv(32 - len(marker))
            if not block or time.monotonic() > deadline:
                raise ValueError('Incomplete loopback response')
            marker.extend(block)
    if hashlib.sha256(marker).hexdigest() != ready['digest'] or process.wait(timeout=60 if firewall else 5) != 0:
        raise ValueError('Unconfirmed loopback')
    if firewall:
        return process.stdout.read(128).decode('ascii').strip()


def trial_process(executable, mode, *args):
    command = [str(executable), '--distribution', DISTRO, '--cd', '/', '--exec', '/usr/bin/python3',
               '-I', '-B', '-c', GUEST.read_text(encoding='utf-8'), mode, *args]
    return subprocess.Popen(command, cwd=executable.parent, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            stdin=subprocess.PIPE if mode != '--loopback' else subprocess.DEVNULL)


def loopback_trial():
    report = inspect_windows(engine=True)
    if report['next'] != 'manual_validation':
        return report | {'ok': False}
    try:
        executable = probe_host.wsl_executable()
        if not executable or names(query(executable, '--list', '--running', '--quiet')).count(DISTRO) != 1:
            raise ValueError('Guest not running')
        with trial_process(executable, '--loopback') as process:
            try:
                verify_loopback(process)
            finally:
                if process.poll() is None:
                    process.terminate()
        return report | {'ok': True, 'loopback': True}
    except (ValueError, OSError, subprocess.SubprocessError, queue.Empty):
        return report | {'ok': False, 'next': 'stop', 'error': 'loopback_unconfirmed'}


def lab_templates(desktop=False):
    root = GUEST.resolve().parents[1]
    checksums = {name: digest for digest, name in (line.split('  ', 1) for line in
                 (root / 'checksums.sha256').read_text(encoding='utf-8').splitlines())}
    sources = {}
    names = filter(wsl_guest_probe.desktop_file, checksums) if desktop else wsl_guest_probe.LAB_FILES
    for name in names:
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError('Unexpected template path')
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != checksums[name]:
            raise ValueError('Unexpected template content')
        sources[name] = data.decode('utf-8')
    return json.dumps(sources).encode() + b'\n'


def read_line(pipe, timeout):
    messages = queue.Queue()

    def receive():
        try:
            messages.put(pipe.readline(256))
        except (ValueError, OSError):
            messages.put(b'')

    threading.Thread(target=receive, daemon=True).start()
    line = messages.get(timeout=timeout)
    if not line.endswith(b'\n'):
        raise ValueError('Incomplete desktop event')
    return line.removesuffix(b'\n').removesuffix(b'\r')


def check_desktop(process, preview):
    ready = json.loads(read_line(process.stdout, 900))
    if (not isinstance(ready, dict) or set(ready) != {'certificate'} or not isinstance(ready['certificate'], str)
            or not re.fullmatch('[0-9a-f]{64}', ready['certificate'])):
        raise ValueError('Unexpected desktop response')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPSConnection('127.0.0.1', 3001, timeout=6, context=context)
    try:
        connection.connect()
        certificate = connection.sock.getpeercert(binary_form=True)
        if hashlib.sha256(certificate).hexdigest() != ready['certificate']:
            raise ValueError('Unexpected desktop certificate')
        connection.request('GET', '/')
        with connection.getresponse() as response:
            if response.status != 200 or b'__SELKIES_DEFER_INITIALIZATION' not in response.read(1024**2):
                raise ValueError('Unexpected desktop page')
    finally:
        connection.close()
    if preview:
        import webbrowser
        if not webbrowser.open('https://127.0.0.1:3001/', new=2):
            raise ValueError('Browser unavailable')
    return ssl.DER_cert_to_PEM_cert(certificate)


def browser_trial(process, certificate):
    identifier = read_line(process.stdout, 20).decode('ascii')
    if not re.fullmatch('[0-9a-f]{16}', identifier):
        raise ValueError('Unexpected fixture identifier')
    config = dict(port=3001, certificate=certificate, identifier=identifier)
    with subprocess.Popen(['node', str(GUEST.with_name('check-desktop-browser.cjs'))], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as browser:
        try:
            browser.stdin.write(json.dumps(config).encode() + b'\n')
            browser.stdin.flush()
            for sender, receiver, event, timeout in (
                    (browser, process, b'uploaded', 85), (process, browser, b'disconnect', 15),
                    (browser, process, b'disconnected', 12), (process, browser, b'reconnect', 20),
                    (browser, process, b'verified', 60)):
                if read_line(sender.stdout, timeout) != event:
                    raise ValueError('Unexpected desktop event')
                if event == b'verified':
                    browser.stdin.close()
                    if browser.wait(timeout=8):
                        raise ValueError('Browser check failed')
                receiver.stdin.write(event + b'\n')
                receiver.stdin.flush()
        finally:
            if browser.poll() is None:
                browser.terminate()


SESSION_STAGES = {
    'wake': 'Wake AgentHarbor-Lab and wait for the dedicated engine',
    'cache': 'Check the public base cache in the guest', 'templates': 'Transfer public templates without resending the base',
    'engine': 'Recheck the dedicated environment and engine', 'bundle': 'Verify the local offline bundle and templates', 'preflight': 'Check guest folders, ports and workspace identity',
    'transfer': 'Transfer and recheck the offline bundle', 'configuration': 'Check the independent egress configuration and timezone', 'images': 'Import images offline and prepare the firewall',
    'isolation': 'Start the desktop and check network isolation', 'chrome': 'Check the internal Chrome install and policy', 'egress': 'Check independent egress and direct-connection blocking',
    'window': 'Wait for the internal Chrome window', 'https': 'Check the local desktop certificate and page', 'running': 'Keep the workspace connected',
    'stop': 'Stop and check cleanup and data retention',
}
PREFLIGHT_ERRORS = {'session_busy', 'engine_not_empty', 'port_unavailable', 'profile_missing', 'profile_unsafe',
                    'profile_unconfirmed', 'profile_exists'}


def recovery_check():
    report = inspect_windows(engine=True) | {'ok': False}
    if report['next'] != 'manual_validation':
        return report
    report['next'] = 'stop'
    try:
        executable = probe_host.wsl_executable()
        if not executable or names(query(executable, '--list', '--running', '--quiet')).count(DISTRO) != 1:
            raise ValueError('Guest unavailable')
        digest = hashlib.sha256(lab_templates(True)).hexdigest()
        raw = query(executable, '--distribution', DISTRO, '--cd', '/', '--exec', '/usr/bin/python3',
                    '-I', '-B', '-', '--recovery', digest, source=GUEST.read_bytes(), timeout=60)
        states = json.loads(raw)
        if not isinstance(states, dict) or states.keys() != {'offline', 'connected'}:
            raise ValueError('Unexpected recovery response')
        for mode, state in states.items():
            if state == 'profile_exists':
                states[mode] = 'templates_match' if mode == 'offline' else 'identity_present'
            elif state == 'transfer-ready':
                states[mode] = 'missing'
            elif state not in ('profile_unsafe', 'profile_unconfirmed'):
                raise ValueError('Unknown profile state')
        safe = not any(value.startswith('profile_') for value in states.values())
        return report | {'ok': safe, 'recovery': states}
    except (OSError, ValueError, subprocess.SubprocessError):
        return report | {'error': 'recovery_unconfirmed'}


class SessionFailure(ValueError):
    def __init__(self, stage):
        self.stage = stage
        super().__init__('Unconfirmed workspace stage: ' + stage)


def workspace_session(folder, mode, wait_for_stop, *, settings=None, progress=None, cache=None, wake=False):
    stage = 'engine'

    def advance(name):
        nonlocal stage
        stage = name
        if progress:
            progress(name)

    try:
        return run_session(folder, mode, wait_for_stop, settings, advance, cache, wake)
    except bundle_check.InvalidBundle:
        raise
    except (OSError, ValueError, KeyError, queue.Empty, http.client.HTTPException, subprocess.SubprocessError):
        raise SessionFailure(stage) from None


def run_session(folder, mode, wait_for_stop, settings, advance, cache, wake):
    if mode not in ('create', 'resume'):
        raise ValueError('Unexpected workspace operation')
    if (cache not in (None, 'save', 'reuse') or (cache == 'reuse') != (folder is None)
            or (cache == 'reuse' and mode != 'resume')):
        raise ValueError('Invalid cache mode')
    connected = settings is not None
    if connected:
        advance('configuration')
        wsl_guest_probe.validate_proxy(settings)
    advance('engine')
    report = inspect_windows(engine=True)
    waking = wake is True and report.get('guest') == 'stopped' and 'error' not in report
    if not waking and report['next'] != 'manual_validation':
        return report | {'ok': False}
    files = None
    if cache != 'reuse':
        advance('bundle')
        files = bundle_check.verified_files(folder, 'amd64', 'chrome' if connected and mode == 'create' else 'base')
    templates = lab_templates(True)
    digest = hashlib.sha256(templates).hexdigest()
    advance('preflight')
    executable = probe_host.wsl_executable()
    if waking:
        if not executable or inspect_windows().get('guest') != 'stopped':
            raise ValueError('Guest state changed')
        advance('wake')
    elif not executable or names(query(executable, '--list', '--running', '--quiet')).count(DISTRO) != 1:
        raise ValueError('Dedicated guest unavailable')
    action = '--connected-' + mode if connected else '--' + mode
    flags = ['--wake'] if waking else []
    with trial_process(executable, *flags, action, digest, *([cache] if cache else [])) as process:
        try:
            with process.stdin as stream:
                if waking:
                    if read_line(process.stdout, 100) != b'engine-ready':
                        raise ValueError('Guest did not start')
                    advance('engine')
                    report = inspect_windows(engine=True) | {'wake_requested': True}
                    if report['next'] != 'manual_validation':
                        return report | {'ok': False}
                    advance('preflight')
                stream.write(wsl_guest_probe.profile_digest(digest, settings).encode() + b'\n')
                stream.flush()
                status = read_line(process.stdout, 60).decode('ascii')
                if status in PREFLIGHT_ERRORS:
                    return report | {'ok': False, 'error': status, 'next': 'stop'}
                if status != 'transfer-ready':
                    raise ValueError('Unverified workspace')
                advance('templates' if cache == 'reuse' else 'transfer')
                stream.write(templates)
                expected = dict(files=0, bytes=0) if cache == 'reuse' else transfer(stream, files)
                stream.write(b'begin-session\n')
                stream.flush()
                if cache:
                    if read_line(process.stdout, 90) != b'cache':
                        raise ValueError('Cache stage not confirmed')
                    advance('cache')
                    expected.update(cache=cache)
                if connected:
                    if read_line(process.stdout, 90) != b'proxy-ready':
                        raise ValueError('Guest not ready for proxy settings')
                    advance('configuration')
                    stream.write(json.dumps(settings).encode() + b'\n')
                    stream.flush()
                stages = ['images', 'isolation']
                if connected:
                    stages.extend(['chrome', 'egress', 'window'])
                for stage in [*stages, 'https']:
                    if read_line(process.stdout, 900) != stage.encode():
                        raise ValueError('Unexpected session event')
                    advance(stage)
                certificate = check_desktop(process, False)
                advance('running')
                wait_for_stop(process, certificate)
                advance('stop')
                stream.write(b'stop\n')
                stream.flush()
            if process.wait(timeout=210):
                raise ValueError('Session failed')
            receipt = json.loads(process.stdout.read(1024))
            expected.update(workspace=mode, stopped=True, retained=True)
            if connected:
                if (not isinstance(receipt, dict) or receipt.get('egress') is not True
                        or receipt.get('chrome') not in ('window', 'awaiting_consent')):
                    raise ValueError('Unconfirmed connected session')
                expected.update(egress=True, chrome=receipt['chrome'])
            if (receipt != expected or receipt['stopped'] is not True or receipt['retained'] is not True
                    or type(receipt['files']) is not int or type(receipt['bytes']) is not int):
                raise ValueError('Unconfirmed session stop')
        finally:
            if process.poll() is None:
                try:
                    process.wait(timeout=210)
                except subprocess.TimeoutExpired:
                    process.terminate()
    return report | {'ok': True, 'session': receipt}


def terminal_session(process, certificate):
    print('Offline workspace ready: https://127.0.0.1:3001/ . Do not skip certificate warnings or sign in. Save your files, then press Enter to stop.',
          file=sys.stderr, flush=True)
    if not sys.stdin.readline() or process.poll() is not None:
        raise ValueError('Terminal session interrupted')


def transfer_trial(files, egress=False, desktop=False, preview=False, interaction=False, chrome=False):
    if sum((preview, interaction, chrome)) > int(desktop) or (desktop and egress):
        raise ValueError('Unexpected desktop mode')
    report = inspect_windows(engine=True)
    if report['next'] != 'manual_validation':
        return report | {'ok': False}
    executable = probe_host.wsl_executable()
    if not executable or names(query(executable, '--list', '--running', '--quiet')).count(DISTRO) != 1:
        return report | {'ok': False, 'guest': 'unchecked', 'next': 'stop', 'error': 'probe_incomplete'}
    templates = lab_templates(desktop) if egress or desktop else None
    mode = ('--preview' if preview else '--desktop') if desktop else '--egress-lab'
    if interaction:
        mode = '--interaction'
    elif chrome:
        mode = '--chrome'
    arguments = (mode, hashlib.sha256(templates).hexdigest()) if templates else ('--trial',)
    with trial_process(executable, *arguments) as process:
        try:
            with process.stdin as stream:
                if templates:
                    stream.write(templates)
                expected = transfer(stream, files)
                if interaction:
                    stream.write(b'begin-interaction\n')
                    stream.flush()
                    browser_trial(process, check_desktop(process, False))
                    expected.update(interaction=True)
            if desktop:
                if not interaction:
                    check_desktop(process, preview)
                expected.update(desktop=True, cleaned=True)
            elif egress:
                expected.update(phases=wsl_guest_probe.PHASES, cleaned=True)
            if process.wait(timeout=1260 if templates else 60):
                raise ValueError('Trial failed')
            receipt = json.loads(process.stdout.read(1024))
            if chrome:
                if not isinstance(receipt, dict) or receipt.get('chrome') not in ('window', 'awaiting_consent'):
                    raise ValueError('Unconfirmed Chrome window')
                expected.update(chrome=receipt['chrome'])
            if (receipt != expected or (templates and receipt.get('cleaned') is not True)
                    or (desktop and receipt.get('desktop') is not True)
                    or (interaction and receipt.get('interaction') is not True)):
                raise ValueError('Unconfirmed transfer')
        finally:
            if process.poll() is None:
                if desktop:
                    try:
                        process.wait(timeout=210)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                else:
                    process.terminate()
    if desktop:
        return report | {'ok': True, 'desktop_trial': expected}
    return report | {'ok': True, 'egress_lab' if egress else 'trial': expected}


def alpine_payload(files, tag, architecture='amd64'):
    images, manifests, _ = offline.pins(architecture)
    identity = images['alpine'][1]
    digest = manifests['alpine']
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        blobs = {}

        def copy_blob(reference):
            name = reference.removeprefix('sha256:')
            path = files[name]
            if not re.fullmatch('[0-9a-f]{64}', name) or not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('Unexpected image blob')
            with path.open('rb') as source:
                data = source.read(8 * 1024**2 + 1)
            if len(data) > 8 * 1024**2 or hashlib.sha256(data).hexdigest() != name:
                raise ValueError('Unexpected image content')
            blobs[name] = folder / name
            blobs[name].write_bytes(data)
            return data

        manifest = copy_blob(digest)
        document = json.loads(manifest)
        if document['config']['digest'] != identity:
            raise ValueError('Unexpected base image')
        for blob in [document['config'], *document['layers']]:
            copy_blob(blob['digest'])
        descriptor = dict(mediaType=document['mediaType'], digest=digest, size=len(manifest),
                          platform=dict(os='linux', architecture=architecture))
        target = folder / 'trial.tar'
        offline.archive(target, {'alpine': descriptor}, blobs, {'alpine': tag})
        return target.read_bytes()


def firewall_payload(files, image, architecture='amd64'):
    root = GUEST.resolve().parents[1]
    checksums = {name: digest for digest, name in (line.split('  ', 1) for line in
                 (root / 'checksums.sha256').read_text(encoding='utf-8').splitlines())}
    sources = {name: (files[name], expected) for name, expected in offline.pins(architecture)[2].items()}
    for name in ('start.sh', 'check.sh'):
        sources[name] = (root / 'firewall' / name, checksums['firewall/' + name])
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w') as archive:
        for name, (path, expected) in sources.items():
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('Invalid firewall source')
            with path.open('rb') as content:
                data = content.read(1024**2)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError('Invalid firewall content')
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return len(image).to_bytes(4, 'big') + image + output.getvalue()


def published_trial(executable, arguments, payload):
    with subprocess.Popen([str(executable), *arguments], cwd=executable.parent, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            with process.stdin as stream:
                stream.write(payload)
            return verify_loopback(process, firewall=True)
        finally:
            if process.poll() is None:
                try:
                    process.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    raise


def container_trial(files, firewall=False):
    report = inspect_windows(engine=True)
    if report['next'] != 'manual_validation':
        return report | {'ok': False}
    tag = 'agent-harbor/trial:' + secrets.token_hex(16)
    payload = alpine_payload(files, tag)
    if firewall:
        payload = firewall_payload(files, payload)
    executable = probe_host.wsl_executable()
    if not executable or names(query(executable, '--list', '--running', '--quiet')).count(DISTRO) != 1:
        return report | {'ok': False, 'next': 'stop', 'error': 'probe_incomplete'}
    arguments = ['--distribution', DISTRO, '--cd', '/', '--exec', '/usr/bin/python3', '-I', '-B', '-c',
                 GUEST.read_text(encoding='utf-8'), '--firewall' if firewall else '--container', tag,
                 hashlib.sha256(payload).hexdigest(), offline.IMAGES['alpine'][1], offline.MANIFESTS['alpine']]
    if firewall:
        result = published_trial(executable, arguments, payload)
    else:
        result = query(executable, *arguments, source=payload, timeout=180).decode('ascii').strip()
    if result == 'engine_not_empty':
        return report | {'ok': False, 'next': 'stop', 'error': 'engine_not_empty'}
    if result != 'isolated_and_removed':
        raise ValueError('Unconfirmed container trial')
    if firewall:
        return report | {'ok': True, 'firewall': True, 'loopback': True, 'cleaned': True}
    return report | {'ok': True, 'container': True, 'cleaned': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=('status', 'probe', 'engine', 'recovery', 'verify', 'download', 'trial', 'loopback',
                                           'container', 'firewall', 'egress-lab', 'desktop', 'create', 'resume', 'import-guest', 'prepare-guest'))
    browser = parser.add_mutually_exclusive_group()
    browser.add_argument('--preview', action='store_true')
    browser.add_argument('--interaction', action='store_true')
    browser.add_argument('--chrome', action='store_true')
    parser.add_argument('--cache', choices=('save', 'reuse'))
    parser.add_argument('--wake', action='store_true', help='Allow starting the dedicated stopped guest for this session')
    parser.add_argument('--confirm', action='store_true')
    parser.add_argument('--folder', type=Path)
    parser.add_argument('--image', type=Path)
    parser.add_argument('--sha256')
    args = parser.parse_args()
    if (args.preview or args.interaction or args.chrome) and args.action != 'desktop':
        parser.error('--preview, --interaction and --chrome require desktop')
    if args.confirm != (args.action not in ('status', 'verify')):
        parser.error('All operations except status and verify require --confirm')
    session = args.action in ('create', 'resume')
    if args.wake and not session:
        parser.error('--wake requires create or resume')
    if args.cache and (not session or (args.cache == 'reuse' and args.action != 'resume')):
        parser.error('--cache save requires create or resume; reuse requires resume')
    if args.action == 'import-guest':
        if not args.image or not args.sha256 or not args.folder:
            parser.error('import-guest requires --image, --sha256 and --folder')
        report = import_guest(args.image, args.sha256, args.folder)
        print(json.dumps(report))
        return int(not report['ok'])
    if args.action == 'prepare-guest':
        if not args.folder:
            parser.error('prepare-guest requires --folder')
        report = wsl_prepare.prepare_guest(args.folder)
        print(json.dumps(report))
        return int(not report['ok'])
    if args.image is not None or args.sha256 is not None:
        parser.error('--image and --sha256 require import-guest')
    if (args.folder is not None) != ((session and args.cache != 'reuse') or args.action in ('verify', 'download', 'trial', 'container', 'firewall', 'egress-lab', 'desktop')):
        parser.error('Unexpected or missing --folder DIRECTORY')
    if session and not sys.stdin.isatty():
        parser.error('A terminal is required to stop the workspace')
    if args.action in ('loopback', 'recovery'):
        report = loopback_trial() if args.action == 'loopback' else recovery_check()
        print(json.dumps(report))
        return int(not report['ok'])
    if args.folder is None and not session:
        report = inspect_windows(guest=args.action == 'probe', engine=args.action == 'engine')
        print(json.dumps(report))
        return int('error' in report or (args.action != 'status' and report['next'] == 'stop'))
    try:
        if session:
            report = workspace_session(args.folder, args.action, terminal_session, cache=args.cache, wake=args.wake,
                                       progress=lambda stage: print(SESSION_STAGES[stage], file=sys.stderr, flush=True))
            print(json.dumps(report))
            return int(not report['ok'])
        if args.action == 'download':
            command = [sys.executable, '-B', str(GUEST.with_name('fetch_images.py')), '--arch', 'amd64',
                       str(args.folder.absolute())]
            subprocess.run(command, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        profile = 'base' if args.action in ('egress-lab', 'desktop') and not args.chrome else 'chrome'
        files = bundle_check.verified_files(args.folder, 'amd64', profile)
        if args.action == 'desktop':
            report = transfer_trial(files, desktop=True, preview=args.preview, interaction=args.interaction, chrome=args.chrome)
        elif args.action in ('trial', 'egress-lab'):
            report = transfer_trial(files, args.action == 'egress-lab')
        elif args.action in ('container', 'firewall'):
            report = container_trial(files, args.action == 'firewall')
        else:
            print(json.dumps(dict(ok=True, arch='amd64', profile='chrome', files=len(files), deployment=False)))
            return 0
        print(json.dumps(report))
        return int(not report['ok'])
    except SessionFailure as error:
        print(json.dumps(dict(ok=False, error='session_unconfirmed', stage=error.stage, deployment=False)))
        return 1
    except bundle_check.InvalidBundle as error:
        reason = error.component
    except (OSError, ValueError, KeyError, queue.Empty, http.client.HTTPException, subprocess.SubprocessError) as error:
        reason = {'create': 'session_unconfirmed', 'resume': 'session_unconfirmed',
                  'trial': 'trial_incomplete', 'container': 'container_unconfirmed',
                  'desktop': 'desktop_unconfirmed',
                  'firewall': 'firewall_unconfirmed', 'egress-lab': 'egress_lab_unconfirmed'}.get(args.action, 'download_incomplete')
        if args.action == 'download' and isinstance(error, subprocess.CalledProcessError) and error.returncode == 3:
            reason = 'resume_refused'
    print(json.dumps(dict(ok=False, error=reason, deployment=False)))
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
