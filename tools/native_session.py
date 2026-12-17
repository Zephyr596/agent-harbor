"""Run one experimental ARM64 app against a verified, disposable local workspace."""
import argparse
import fcntl
import getpass
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
import tempfile
import warnings

import harbor
import launch_result
import native_apps
import native_keyring as keyring
import offline
import snapshot
import verify

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / 'policies/native-app-arm64.json'
OPENER = ROOT / 'tools/native_open.py'
PROXY = 'http://127.0.0.1:2080'


def workspace():
    if platform.system() != 'Linux' or platform.machine() != 'aarch64' or os.geteuid() == 0:
        raise ValueError('Expected a non-root Linux ARM64 user')
    checks = verify.integrity(ROOT)
    if not all(checks.values()):
        raise ValueError('Project integrity failed')
    values, _ = harbor.configuration()
    marker = ROOT / '.harbor/install'
    if harbor.egress_state() == 'pending' or marker.resolve() != marker or marker.read_text() != snapshot.fingerprint(ROOT):
        raise ValueError('Unmanaged or changed workspace')
    if (int(values['SANDBOX_UID']), int(values['SANDBOX_GID'])) != (os.getuid(), os.getgid()):
        raise ValueError('Desktop user mismatch')
    engine = harbor.docker('version', '--format', '{{.Server.Version}} {{.Server.Arch}}')
    if engine.returncode or engine.stdout.strip() != '29.5.2 arm64':
        raise ValueError('Unvalidated Docker version')
    result = harbor.docker('inspect', 'sandbox-firewall', 'sandbox-webtop')
    if result.returncode:
        raise ValueError('Missing workspace')
    firewall, desktop = json.loads(result.stdout)
    verify.runtime(ROOT, checks, False)
    if not all(checks.values()):
        raise ValueError('Local checks failed')
    if not offline.matches('webtop', desktop['Image'], 'arm64'):
        raise ValueError('Expected the pinned ARM64 Webtop image')
    if not verify.native_files(ROOT, desktop):
        raise ValueError('Expected managed desktop file directories')
    if (not re.fullmatch('[a-f0-9]{64}', firewall['Id'])
            or desktop['HostConfig']['NetworkMode'] != 'container:' + firewall['Id']):
        raise ValueError('Invalid firewall namespace')
    current = harbor.docker('inspect', '--format', '{{.Id}}', 'sandbox-firewall', 'sandbox-webtop')
    if current.returncode or current.stdout.splitlines() != [firewall['Id'], desktop['Id']]:
        raise ValueError('Workspace changed during verification')
    return firewall['Id'], desktop['Image']


def private_home(app):
    if app not in native_apps.APPS:
        raise ValueError('Unsupported app')
    return offline.native_directory(ROOT, app, create=True)


def mount_home(app):
    home = private_home(app)
    target = home / ('Downloads' if app == 'chrome' else 'projects')
    target.mkdir(mode=0o700, exist_ok=True)
    info = target.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
            or target.is_mount() or any(target.iterdir())):
        raise ValueError('Unsafe or nonempty application mount target')
    return home


def file_mounts(app):
    if app == 'chrome':
        return {'/config/Downloads': offline.native_directory(ROOT, 'downloads')}
    if app == 'claude':
        return offline.project_mounts(ROOT)
    raise ValueError('Unsupported app')


def link_files(app):
    directory = ROOT / 'policies/native-links'
    return {'/usr/bin/xdg-open': OPENER,
            '/usr/share/applications/harbor-link.desktop': directory / (app + '.desktop'),
            '/etc/xdg/mimeapps.list': directory / (app + '.list')}


def checked_password(password):
    if not isinstance(password, str) or not password.strip() or len(password.encode()) > 1024 or any(char in password for char in '\0\r\n'):
        raise ValueError('Invalid password')
    return password.encode()


def keyring_password(home, dialog=None):
    if dialog is None and not sys.stdin.isatty():
        raise ValueError('Interactive terminal required')
    login = home / '.local/share/keyrings/login.keyring'
    if login.resolve() != login or login.is_symlink():
        raise ValueError('Unexpected keyring path')
    create = not login.exists()
    if create and any(home.iterdir()):
        raise ValueError('Existing profile without keyring')
    if not create:
        info = login.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise ValueError('Unsafe keyring')
        with login.open('rb') as stream:
            if stream.read(16) != b'GnomeKeyring\n\r\0\n':
                raise ValueError('Unknown keyring format')
    if dialog is not None:
        if sys.stdin.isatty() or sys.stdout.isatty() or not re.fullmatch('[0-9a-f]{32}', dialog):
            raise ValueError('Private launcher pipe required')
        print('create' if create else 'unlock', dialog, flush=True)
        answer = json.loads(sys.stdin.buffer.readline(8192))
        if answer is None:
            raise LaunchFailure('cancelled')
        return checked_password(answer)
    else:
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            password = checked_password(getpass.getpass('New Claude keyring password: ' if create else 'Unlock Claude keyring: '))
            if create and password != getpass.getpass('Repeat keyring password: ').encode():
                raise ValueError('Passwords differ')
    return password


def command(app, directory, firewall_id, image, persistent=False, secrets=None):
    executable = Path('/') / native_apps.APPS[app][2]
    if ',' in str(directory) or ',' in str(ROOT):
        raise ValueError('Unsupported mount path')
    args = ['run', '--pull=never', '--name', 'harbor-native-' + app, '--rm', '--read-only',
            '--label', 'agent-harbor.workspace=' + str(ROOT), '--label', 'agent-harbor.app=' + app,
            '--label', 'agent-harbor.package=' + native_apps.package(app)[0]['sha256'],
            '--network=container:' + firewall_id, '--cap-drop=ALL', '--security-opt=no-new-privileges:true',
            '--security-opt=seccomp=' + str(PROFILE), '--user', f'{os.getuid()}:{os.getgid()}',
            '--tmpfs', '/tmp:rw,nosuid,nodev,mode=1777', '--shm-size=512m', '--pids-limit=512',
            '--mount', f'type=bind,src={directory},dst={executable.parent},readonly',
            '--env', 'HOME=/config', '--env', 'DISPLAY=:1', '--env', 'HTTP_PROXY=' + PROXY,
            '--env', 'HTTPS_PROXY=' + PROXY, '--ulimit', 'core=0:0']
    for target, source in link_files(app).items():
        args.extend(['--mount', f'type=bind,src={source},dst={target},readonly'])
    if persistent:
        args.extend(['--mount', f'type=bind,src={mount_home(app)},dst=/config,bind-recursive=disabled'])
        for target, source in file_mounts(app).items():
            args.extend(['--mount', f'type=bind,src={source},dst={target},bind-recursive=disabled'])
    else:
        args.extend(['--tmpfs', f'/config:rw,nosuid,nodev,mode=0700,uid={os.getuid()},gid={os.getgid()}'])
    if app == 'chrome':
        policy = ROOT / 'policies/chrome-managed.json'
        args.extend(['--mount', f'type=bind,src={policy},dst=/etc/opt/chrome/policies/managed/sandbox-proxy.json,readonly'])
    flags = ['--ozone-platform=x11', '--proxy-server=' + PROXY]
    if persistent and app == 'claude':
        if not secrets or ',' in str(secrets):
            raise ValueError('Private keyring required')
        args.extend(['-i', '--mount', f'type=bind,src={secrets},dst={keyring.LIBRARY},readonly',
                     '--mount', f'type=bind,src={secrets}/passwd,dst=/etc/passwd,readonly',
                     '--mount', f'type=bind,src={ROOT}/tools/native_keyring.py,dst={keyring.LAUNCHER},readonly',
                     '--env', 'LD_LIBRARY_PATH=' + keyring.LIBRARY, '--env', 'XDG_RUNTIME_DIR=' + keyring.RUNTIME,
                     '--env', 'DBUS_SESSION_BUS_ADDRESS=' + keyring.BUS])
        return [*args, '--entrypoint', '/usr/bin/python3', image, '-I', keyring.LAUNCHER, str(executable), keyring.STORE, *flags]
    return [*args, '--entrypoint', str(executable), image, *flags]


def session_checks(app, container, firewall_id, image):
    config = container['Config']
    host = container['HostConfig']
    labels = config.get('Labels') or {}
    options = host.get('SecurityOpt') or []
    profiles = [json.loads(item.partition('=')[2]) for item in options if item.startswith('seccomp=')]
    executable = Path('/') / native_apps.APPS[app][2]
    mounts = {item['Destination']: item for item in container['Mounts']}
    home = mounts.get('/config', {})
    private = ROOT / 'native-data' / app
    temporary = '/config' in (host.get('Tmpfs') or {})
    protected = app == 'claude' and not temporary
    try:
        expected = {} if temporary else file_mounts(app)
        writable = {target for target, mount in mounts.items() if mount.get('RW') and mount.get('Type') != 'tmpfs'}
        files = verify.project_access(container, expected) and writable == (set() if temporary else {'/config', *expected})
    except (OSError, ValueError):
        files = False
    policy = mounts.get('/etc/opt/chrome/policies/managed/sandbox-proxy.json', {})
    return {
        'identity': (labels.get('agent-harbor.workspace') == str(ROOT) and labels.get('agent-harbor.app') == app
                     and labels.get('agent-harbor.package') == native_apps.package(app)[0]['sha256']
                     and container['Image'] == image and config['Entrypoint'] == (['/usr/bin/python3'] if protected else [str(executable)])),
        'keyring_policy': not protected or (
            config['Cmd'][:4] == ['-I', keyring.LAUNCHER, str(executable), keyring.STORE]
            and mounts.get(keyring.LAUNCHER, {}).get('Source') == str(ROOT / 'tools/native_keyring.py')
            and all(mounts.get(target, {}).get('RW') is False for target in (keyring.LAUNCHER, keyring.LIBRARY, '/etc/passwd'))
            and 'DBUS_SESSION_BUS_ADDRESS=' + keyring.BUS in config['Env']),
        'running': container['State']['Running'] and not container['State']['Paused'],
        'workspace_files': files,
        'firewall': host['NetworkMode'] == 'container:' + firewall_id,
        'container_restricted': (host['ReadonlyRootfs'] and not host['Privileged'] and not host.get('CapAdd')
                                 and 'ALL' in host['CapDrop'] and config['User'] == f'{os.getuid()}:{os.getgid()}'
                                 and 'no-new-privileges:true' in options and container['AppArmorProfile'] == 'docker-default'),
        'seccomp_profile': profiles == [json.loads(PROFILE.read_bytes())],
        'profile_isolated': (temporary and not home) or (not temporary and home.get('Source') == str(private)
                                                         and home.get('RW') is True and private.resolve() == private),
        'application_readonly': mounts.get(str(executable.parent), {}).get('RW') is False,
        'link_handler': all(mounts.get(target, {}).get('Source') == str(source) and mounts[target].get('RW') is False
                            for target, source in link_files(app).items()),
        'managed_proxy': ('--proxy-server=' + PROXY in config['Cmd'] and (app != 'chrome' or (
            policy.get('Source') == str(ROOT / 'policies/chrome-managed.json') and policy.get('RW') is False))),
    }


def check_session(app, expected_id=None):
    identity = workspace()
    result = harbor.docker('inspect', 'harbor-native-' + app)
    if result.returncode:
        return {'app': app, 'passed': False, 'error': 'session_unavailable'}
    container, = json.loads(result.stdout)
    if expected_id is not None and container.get('Id') != expected_id:
        return {'app': app, 'passed': False, 'error': 'session_changed'}
    checks = session_checks(app, container, *identity)
    report = {'app': app, 'passed': False, 'checks': checks}
    if not all(checks.values()):
        return report
    if app == 'claude' and '/config' not in (container['HostConfig'].get('Tmpfs') or {}):
        result = harbor.docker('exec', container['Id'], '/usr/bin/python3', '-I', keyring.LAUNCHER, '--check')
        checks['keyring_unlocked'] = result.returncode == 0
    desktop = {}
    harbor.read_apps(desktop)
    checks['desktop_ready'] = desktop['desktop_ready']
    checks['window'] = desktop[app]['running']
    if app == 'chrome':
        report['first_run'] = desktop['chrome']['first_run']
        checks['first_run_clear'] = not report['first_run']
    with (ROOT / 'tools/renderer_check.py').open('rb') as script:
        probe = harbor.docker('exec', '-i', container['Id'], '/usr/bin/python3', '-I', '-', stdin=script)
    evidence = json.loads(probe.stdout or '{}')
    report['renderer_count'] = int(evidence.get('renderer_count', 0))
    checks['renderer_isolation'] = (probe.returncode == 0 and evidence.get('passed') is True
                                    and report['renderer_count'] > 0)
    report['passed'] = all(checks.values())
    return report


def session_status(app):
    try:
        report = check_session(app)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, RuntimeError, harbor.Failure):
        return {'state': 'unverified', 'passed': False}
    if report['passed']:
        state = 'ready'
    elif report.get('first_run') and report['checks']['desktop_ready']:
        state = 'awaiting_consent'
    else:
        state = 'unverified'
    return dict(report, state=state)


class LaunchFailure(ValueError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def launch(app, folder, persistent=False, dialog=None):
    with (ROOT / 'checksums.sha256').open() as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return run_session(app, folder, persistent, dialog)


def run_session(app, folder, persistent, dialog=None):
    identity = workspace()
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp).resolve()
        try:
            directory = native_apps.unpack(folder, stage, app)
            secrets = native_apps.unpack_keyring(folder, stage) if persistent and app == 'claude' else None
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            raise LaunchFailure('package') from error
        try:
            password = keyring_password(private_home(app), dialog) if secrets else None
        except LaunchFailure:
            raise
        except (ValueError, OSError) as error:
            raise LaunchFailure('keyring_input') from error
        if workspace() != identity:
            raise ValueError('Workspace changed during staging')
        args = command(app, directory, *identity, persistent=persistent, secrets=secrets)
        with subprocess.Popen(['sudo', '-n', 'docker', '--host=unix:///var/run/docker.sock', *args],
                              stdin=subprocess.PIPE if password else subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env={'PATH': os.environ['PATH'], 'HOME': str(Path.home())}) as process:
            if password:
                process.stdin.write(password)
                process.stdin.close()
                del password
            return process.wait()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('app', choices=tuple(native_apps.APPS))
    parser.add_argument('--offline', type=Path)
    parser.add_argument('--dialog-id', help=argparse.SUPPRESS)
    profiles = parser.add_mutually_exclusive_group(required=True)
    profiles.add_argument('--temporary-profile', action='store_true', help='Discard app data on exit; do not sign in')
    profiles.add_argument('--persistent-profile', action='store_true', help='Keep a private test profile; Claude requires an interactive keyring password')
    profiles.add_argument('--check', action='store_true', help='Observe the named session without launching an app')
    args = parser.parse_args()
    if args.dialog_id is not None and (args.app != 'claude' or not args.persistent_profile):
        parser.error('Invalid dialog session')
    if args.check == bool(args.offline):
        parser.error('Use --offline only for launching an application')
    try:
        if args.check:
            report = check_session(args.app)
            print(json.dumps(report))
            raise SystemExit(0 if report['passed'] else 1)
        code = launch(args.app, args.offline, args.persistent_profile, args.dialog_id)
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
        parser.exit(launch_result.EXIT_CODES['cancelled'], 'Interactive session cancelled or secure input unavailable. Check status before retrying.\n')
    except LaunchFailure as error:
        parser.exit(launch_result.EXIT_CODES[error.reason], 'Native launch stopped at stage: ' + error.reason + '\n')
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, RuntimeError, harbor.Failure):
        if args.check:
            print(json.dumps({'app': args.app, 'passed': False, 'error': 'session_check_failed'}))
            raise SystemExit(1)
        parser.exit(launch_result.EXIT_CODES['preflight'], 'Native session preparation failed. No fallback attempted.\n')
    if code == 78 and args.app == 'claude' and args.persistent_profile:
        parser.exit(launch_result.EXIT_CODES['keyring_start'], 'Check keyring startup and the application exit.\n')
    if code in (125, 126, 127):
        parser.exit(launch_result.EXIT_CODES['container'], 'Check application container startup.\n')
    if code:
        parser.exit(launch_result.EXIT_CODES['process'], 'Native session ended unsuccessfully. Check workspace and app status before retrying.\n')
