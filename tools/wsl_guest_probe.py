"""Fixed probes and opt-in temporary trials for the dedicated Windows test distribution."""
from contextlib import ExitStack
import base64
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile

ENGINE = Path('/run/docker.sock')
SYSTEM_ENV = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'LC_ALL': 'C'}
LAB_FILES = ('.env.example', 'firewall/start.sh', 'firewall/check.sh', 'config/sing-box.template.json',
             'server/sing-box.shadowsocks.example.json', 'tools/prepare.py', 'tools/offline.py', 'tools/verify.py',
             'tools/check_egress_lab.py', 'tools/egress_fixture.py')
PHASES = ['baseline', 'dns-down', 'dns-restored', 'proxy-down', 'proxy-restored', 'client-down', 'client-restored']
DESKTOP_FILES = LAB_FILES[:4] + ('config/sing-box.direct.template.json', 'tools/prepare.py', 'tools/offline.py', 'tools/verify.py', 'tools/wsl_desktop.py',
                                'tools/desktop_fixture.py',
                                'compose.yaml', 'apps.lock.json', 'claude-update.lock.json', 'policies/chrome-managed.json',
                                'tools/install-proot-app.py', 'tools/install-secret-service.sh', 'tools/update-claude.py')


def desktop_file(name):
    return name in DESKTOP_FILES or (name.startswith(('desktop/', 'seed/home/')) and
            all(part not in ('', '.', '..') for part in name.split('/')) and '\\' not in name)


def mounts(text):
    root = None
    shared = False
    for line in text.splitlines():
        fields, details = line.split(' - ', 1)
        point = fields.split()[4]
        kind = details.split()[0].lower()
        if point == '/':
            root = kind
        if kind in ('drvfs', '9p', 'virtiofs', 'cifs') or point in ('/run/docker.sock', '/var/run/docker.sock'):
            shared = True
    return root == 'ext4', not shared


def inspect_guest():
    release = platform.freedesktop_os_release()
    root, private = mounts(Path('/proc/self/mountinfo').read_text())
    docker = Path('/usr/bin/docker')
    return {
        'linux_x64': platform.system() == 'Linux' and platform.machine() == 'x86_64',
        'wsl2_kernel': 'microsoft-standard-wsl2' in platform.release().lower(),
        'ubuntu_24_04': release.get('ID') == 'ubuntu' and release.get('VERSION_ID') == '24.04',
        'regular_user': os.getuid() != 0 and os.getgid() != 0,
        'python_310': sys.version_info >= (3, 10),
        'root_ext4': root,
        'no_shared_mounts_seen': private,
        'no_windows_interop_seen': not Path('/proc/sys/fs/binfmt_misc/WSLInterop').exists(),
        'systemd': Path('/proc/1/comm').read_text().strip() == 'systemd',
        'disk_10_gib': shutil.disk_usage('/').free >= 10 * 1024**3,
        'docker_cli': (docker.is_file() and docker.resolve() == docker and docker.stat().st_uid == 0
                       and not docker.stat().st_mode & 0o022 and os.access(docker, os.X_OK)),
        'docker_socket': ENGINE.exists() and ENGINE.resolve() == ENGINE and stat.S_ISSOCK(ENGINE.lstat().st_mode),
        'curl': Path('/usr/bin/curl').is_file(),
    }


def system_output(*command):
    return subprocess.check_output(command, env=SYSTEM_ENV, cwd='/', timeout=3, text=True,
                                   stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL).strip()


def daemon_pid():
    output = system_output('/usr/bin/systemctl', 'show', 'docker.service', '-p', 'ActiveState', '-p', 'MainPID')
    properties = dict(line.split('=', 1) for line in output.splitlines())
    pid = int(properties.get('MainPID', '0'))
    if properties.get('ActiveState') != 'active' or pid <= 1 or Path(f'/proc/{pid}/comm').read_text().strip() != 'dockerd':
        raise ValueError('Dedicated daemon not active')
    return pid


def engine_info():
    initial = ENGINE.lstat()
    if (ENGINE.resolve() != ENGINE or not stat.S_ISSOCK(initial.st_mode) or initial.st_uid != 0
            or initial.st_mode & 0o007 or ENGINE.is_mount()):
        raise ValueError('Unexpected engine socket')
    pid = daemon_pid()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(str(ENGINE))
        peer, uid, _ = struct.unpack('3i', client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != 0 or peer not in (pid, 1):
            raise ValueError('Unexpected engine peer')
        if peer == 1:
            unit = system_output('/usr/bin/systemctl', 'show', 'docker.socket', '-p', 'ActiveState', '-p', 'Listen',
                                 '-p', 'Triggers')
            settings = dict(line.split('=', 1) for line in unit.splitlines())
            if (settings.get('ActiveState') != 'active' or settings.get('Triggers') != 'docker.service'
                    or settings.get('Listen') != '/run/docker.sock (Stream)'):
                raise ValueError('Unexpected system socket')
        if not os.path.samestat(initial, ENGINE.lstat()) or daemon_pid() != pid:
            raise ValueError('Engine changed')
        client.sendall(b'GET /v1.47/info HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
        with http.client.HTTPResponse(client) as response:
            response.begin()
            data = response.read(262145)
            if response.status != 200 or len(data) > 262144 or response.length not in (0, None):
                raise ValueError('Unexpected engine response')
    info = json.loads(data)
    if not isinstance(info, dict) or daemon_pid() != pid or not os.path.samestat(initial, ENGINE.lstat()):
        raise ValueError('Unconfirmed engine')
    return info


def engine_checks():
    info = engine_info()
    try:
        version = system_output('/usr/bin/docker', '--host=unix:///run/docker.sock', 'compose', 'version', '--short')
        compose = bool(re.fullmatch(r'v?[0-9]+\.[0-9]+\.[0-9]+(?:[-+][\w.-]+)?', version))
    except (OSError, subprocess.SubprocessError):
        compose = False
    security = info.get('SecurityOptions')
    return {
        'engine_linux_x64': info.get('OSType') == 'linux' and info.get('Architecture') in ('x86_64', 'amd64'),
        'guest_kernel_match': info.get('KernelVersion') == platform.release(),
        'local_data_root': info.get('DockerRootDir') == '/var/lib/docker',
        'no_containers': type(info.get('Containers')) is int and info['Containers'] == 0,
        'seccomp_default': isinstance(security, list) and 'name=seccomp,profile=builtin' in security,
        'compose_version': compose,
    }


def probe(engine=False):
    checks = inspect_guest()
    if engine and all(checks.values()):
        try:
            checks.update(engine_checks())
        except (OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException):
            pass
    return checks


def rehearse(stream, parent):
    with tempfile.TemporaryDirectory(dir=parent, prefix='.harbor-trial-') as temporary:
        return receive_blobs(stream, Path(temporary))


def receive_blobs(stream, folder, *, interaction=False, session=False):
    entries = json.loads(stream.readline(16384))
    if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
        raise ValueError('Invalid bundle manifest')
    total = 0
    for expected, size in entries:
        if not re.fullmatch('[a-f0-9]{64}', expected) or type(size) is not int or size <= 0:
            raise ValueError('Unexpected blob')
        total += size
    if total > 3 * 1024**3 or shutil.disk_usage(folder).free < total + 1024**3:
        raise ValueError('Insufficient staging space')
    for expected, size in entries:
        target = folder / expected
        remaining = size
        with target.open('xb') as output:
            while remaining:
                block = stream.read(min(remaining, 1024**2))
                if not block:
                    raise ValueError('Short transfer')
                output.write(block)
                remaining -= len(block)
        digest = hashlib.sha256()
        with target.open('rb') as content:
            for block in iter(lambda: content.read(1024**2), b''):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise ValueError('Damaged transfer')
    if interaction or session:
        if stream.readline(32) != (b'begin-session\n' if session else b'begin-interaction\n'):
            raise ValueError('Missing transfer boundary')
    elif stream.read(1):
        raise ValueError('Extra transfer data')
    return {'files': len(entries), 'bytes': total}


def docker(*args, payload=None):
    result = subprocess.run(['/usr/bin/docker', '--host=unix:///run/docker.sock', *args],
                            env=SYSTEM_ENV, cwd='/', input=payload, stdin=subprocess.DEVNULL if payload is None else None,
                            capture_output=True, timeout=30, check=True)
    return result.stdout.decode().strip()


def empty_engine():
    return not docker('ps', '--all', '--quiet') and not docker('image', 'ls', '--all', '--quiet')


def receive_templates(stream, root, expected, desktop=False):
    data = stream.readline(4 * 1024**2 if desktop else 512 * 1024)
    if not data.endswith(b'\n') or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('Template transfer mismatch')
    templates = json.loads(data)
    if not isinstance(templates, dict):
        raise ValueError('Unexpected lab templates')
    if desktop:
        if not set(DESKTOP_FILES).issubset(templates) or not all(map(desktop_file, templates)):
            raise ValueError('Unexpected desktop files')
    elif set(templates) != set(LAB_FILES):
        raise ValueError('Unexpected lab templates')
    for name in templates:
        target = root / name
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open('x', encoding='utf-8') as output:
            output.write(templates[name])
        if desktop and name.startswith('desktop/'):
            target.chmod(0o755 if name.endswith('.sh') else 0o644)
            for parent in target.parents:
                if parent == root:
                    break
                parent.chmod(0o755)
        if name in ('seed/home/.local/lib/sandbox-links/xdg-open', 'tools/install-secret-service.sh'):
            target.chmod(0o755)


def lab_docker(*args, timeout=30, stdin=subprocess.DEVNULL):
    return subprocess.run(['/usr/bin/docker', '--host=unix:///run/docker.sock', *args], env=SYSTEM_ENV,
                          cwd='/', stdin=stdin, capture_output=True, text=True, timeout=min(timeout, 300))


def profile_identity(profile, expected, architecture):
    data = profile / 'webtop-data'
    info = data.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_dev != profile.stat().st_dev
            or data.is_mount() or not (data / '.config').is_dir() or (data / '.config').is_symlink()):
        raise ValueError('Unexpected desktop data')
    return dict(schema=1, templates=expected, arch=architecture, uid=os.getuid(), gid=os.getgid(),
                directory=profile.stat().st_ino, desktop=info.st_ino)


def check_profile(profile, expected, architecture):
    marker = profile / 'identity.json'
    info = marker.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077
            or info.st_size > 1024):
        raise ValueError('Unsafe identity')
    raw = marker.read_bytes()
    if expected is None:
        match = re.search(rb'"templates": "([0-9a-f]{64})"', raw)
        if not match:
            raise ValueError('Missing identity')
        expected = match[1].decode()
    if raw != json.dumps(profile_identity(profile, expected, architecture)).encode():
        raise ValueError('Unrecognized workspace')


def workspace_home(parent):
    import pwd
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if (not home.is_absolute() or home.resolve() != home or home.parent != Path('/home') or home.is_mount()
            or home.stat().st_uid != os.getuid() or home.stat().st_mode & 0o022 or home.stat().st_dev != parent.stat().st_dev):
        raise ValueError('Private home required')
    return home


def validate_proxy(settings):
    fields = {'EGRESS_SERVER_IP', 'EGRESS_SERVER_PORT', 'SS_PASSWORD', 'DNS_UPSTREAM_IP', 'DNS_UPSTREAM_PORT',
              'EXPECTED_EGRESS_IP', 'SANDBOX_TZ'}
    # Settings from before direct mode carry no EGRESS_MODE and mean shadowsocks.
    if (not isinstance(settings, dict) or settings.keys() - {'EGRESS_MODE'} != fields
            or not all(isinstance(value, str) and len(value) <= 128 for value in settings.values())):
        raise ValueError('Invalid proxy settings')
    direct = settings.get('EGRESS_MODE', 'shadowsocks') == 'direct'
    if settings.get('EGRESS_MODE', 'shadowsocks') not in ('direct', 'shadowsocks'):
        raise ValueError('Invalid egress mode')
    if direct and (settings['EGRESS_SERVER_IP'] or settings['SS_PASSWORD']):
        raise ValueError('Direct mode takes no proxy')
    for field in ('EGRESS_SERVER_IP', 'DNS_UPSTREAM_IP', 'EXPECTED_EGRESS_IP'):
        if field == 'EXPECTED_EGRESS_IP' and not settings[field]:
            continue
        if field == 'EGRESS_SERVER_IP' and direct:
            continue
        try:
            address = ipaddress.IPv4Address(settings[field])
        except ValueError:
            raise ValueError('Invalid IPv4 address') from None
        if address.is_loopback or address.is_link_local or address.is_unspecified or address.is_multicast or address.is_reserved:
            raise ValueError('Invalid proxy address')
    for field in ('EGRESS_SERVER_PORT', 'DNS_UPSTREAM_PORT'):
        if not re.fullmatch('[1-9][0-9]{0,4}', settings[field]) or int(settings[field]) > 65535:
            raise ValueError('Invalid port')
    zone = settings['SANDBOX_TZ']
    if (settings['EGRESS_SERVER_PORT'] == '53' or not re.fullmatch(r'[a-zA-Z0-9_+-]+(?:/[a-zA-Z0-9_+-]+)*', zone)
            or not direct and (not re.fullmatch('[A-Za-z0-9+/]{22}==', settings['SS_PASSWORD'])
                               or base64.b64encode(base64.b64decode(settings['SS_PASSWORD'])).decode() != settings['SS_PASSWORD'])):
        raise ValueError('Invalid proxy configuration')


def profile_digest(expected, settings):
    if settings is None:
        return expected
    public = {key: value for key, value in settings.items() if key != 'SS_PASSWORD'}
    if public.get('EGRESS_MODE') == 'shadowsocks':
        # Keep the identity of workspaces created before EGRESS_MODE existed.
        del public['EGRESS_MODE']
    return hashlib.sha256(expected.encode() + json.dumps(public, sort_keys=True).encode()).hexdigest()


def session_preflight(profile, mode, identity, architecture):
    if not empty_engine():
        return 'engine_not_empty'
    with socket.socket() as listener:
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(('127.0.0.1', 3001))
            listener.listen(1)
        except OSError:
            return 'port_unavailable'
    return profile_status(profile, mode, identity, architecture)


def profile_status(profile, mode, identity, architecture):
    try:
        info = profile.lstat()
    except FileNotFoundError:
        return 'transfer-ready' if mode == 'create' else 'profile_missing'
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
            or profile.is_mount() or info.st_dev != profile.parent.stat().st_dev):
        return 'profile_unsafe'
    try:
        check_profile(profile, identity, architecture)
    except (OSError, ValueError):
        return 'profile_unconfirmed'
    return 'profile_exists' if mode == 'create' else 'transfer-ready'


def workspace_session(stream, parent, expected, mode, *, architecture='amd64', connected=False, cache=None):
    import fcntl
    if mode not in ('create', 'resume', 'recovery'):
        raise ValueError('Unknown workspace operation')
    if cache not in (None, 'save', 'reuse') or (mode != 'resume' and cache == 'reuse'):
        raise ValueError('Invalid cache mode')
    home = workspace_home(parent)
    descriptor = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if mode != 'recovery':
                print('session_busy', flush=True)
            raise ValueError('Session busy') from None
        if mode == 'recovery':
            if not empty_engine():
                raise ValueError('Dedicated engine not empty')
            return dict(offline=profile_status(home / '.agent-harbor-lab', 'create', expected, architecture),
                        connected=profile_status(home / '.agent-harbor-connected', 'create', None, architecture))
        return locked_session(stream, parent, expected, mode, home, architecture, connected, cache)
    finally:
        os.close(descriptor)


def locked_session(stream, parent, expected, mode, home, architecture, connected, cache):
    import fcntl
    profile = home / ('.agent-harbor-connected' if connected else '.agent-harbor-lab')
    header = stream.readline(66)
    if not re.fullmatch(rb'[0-9a-f]{64}\n', header):
        raise ValueError('Missing workspace identity')
    identity_digest = header[:-1].decode('ascii')
    result = session_preflight(profile, mode, identity_digest, architecture)
    print(result, flush=True)
    if result != 'transfer-ready':
        raise ValueError('Workspace preflight failed')
    with tempfile.TemporaryDirectory(dir=parent, prefix='.harbor-session-') as temporary, ExitStack() as locks:
        root = Path(temporary)
        receive_templates(stream, root, expected, desktop=True)
        images = root / 'images'
        images.mkdir()
        if cache == 'reuse':
            if stream.readline(32) != b'begin-session\n':
                raise ValueError('Unexpected cached session payload')
            receipt = dict(files=0, bytes=0)
        else:
            receipt = receive_blobs(stream, images, session=True)
        require_engine()
        if not empty_engine():
            raise ValueError('Dedicated engine not empty')
        sys.path.insert(0, str(root / 'tools'))
        import wsl_desktop
        if cache:
            print('cache', flush=True)
            wsl_desktop.cache_base(root, home, architecture, cache)
            receipt['cache'] = cache
        settings = None
        if connected:
            from zoneinfo import ZoneInfo
            print('proxy-ready', flush=True)
            raw = stream.readline(2048)
            if architecture != 'amd64' or not raw.endswith(b'\n'):
                raise ValueError('Invalid connected session')
            settings = json.loads(raw)
            validate_proxy(settings)
            ZoneInfo(settings['SANDBOX_TZ'])
        expected = profile_digest(expected, settings)
        if expected != identity_digest:
            raise ValueError('Workspace identity changed')
        if mode == 'create':
            profile.mkdir(mode=0o700)
        descriptor = os.open(profile, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        locks.callback(os.close, descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or profile.is_mount() or info.st_dev != home.stat().st_dev:
            raise ValueError('Unsafe workspace')
        if mode == 'resume':
            check_profile(profile, expected, architecture)
        elif any(profile.iterdir()):
            raise ValueError('Workspace exists')
        if architecture == 'arm64' and mode == 'create':
            (profile / '.harbor').mkdir(mode=0o700)
        def ready():
            if mode == 'create':
                identity = profile_identity(profile, expected, architecture)
                with (profile / 'identity.json').open('xb') as marker:
                    os.fchmod(marker.fileno(), 0o600)
                    marker.write(json.dumps(identity).encode())
                    marker.flush()
                    os.fsync(marker.fileno())
                os.fsync(descriptor)
            check_profile(profile, expected, architecture)

        options = {'settings': settings, 'resume': mode == 'resume'} if connected else {}
        state = wsl_desktop.preview(root, architecture, lab_docker, docker, None, stream, workspace=profile, ready=ready, **options)
        if connected:
            receipt.update(chrome=state, egress=True)
        check_profile(profile, expected, architecture)
    return receipt | {'workspace': mode, 'stopped': True, 'retained': True}


def require_engine():
    flags = probe(True)
    if not flags.get('no_containers') or not all(flags.values()):
        raise ValueError('Unverified dedicated engine')


def wait_for_engine():
    import time
    deadline = time.monotonic() + 45
    while True:
        checks = inspect_guest()
        socket_ready = checks.pop('docker_socket')
        if not all(checks.values()):
            raise ValueError('Guest prerequisites not met')
        if socket_ready and system_output('/usr/bin/systemctl', 'show', 'docker.service', '-p', 'ActiveState', '--value') == 'active':
            break
        if time.monotonic() >= deadline:
            raise TimeoutError('Engine not ready')
        time.sleep(1)
    require_engine()
    print('engine-ready', flush=True)


def egress_trial(stream, parent, expected, seconds=None, interaction=False, chrome=False):
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=parent, prefix='.harbor-egress-') as temporary:
        root = Path(temporary)
        receive_templates(stream, root, expected, desktop=seconds is not None)
        images = root / 'images'
        images.mkdir()
        receipt = receive_blobs(stream, images, interaction=interaction)
        flags = probe(True)
        if not flags.get('no_containers') or not all(flags.values()) or not empty_engine():
            raise ValueError('Dedicated engine not available')
        if seconds is not None:
            sys.path.insert(0, str(root / 'tools'))
            import wsl_desktop
            state = wsl_desktop.preview(root, 'amd64', lab_docker, docker, seconds, stream if interaction else None,
                                        chrome=chrome)
            if chrome:
                receipt['chrome'] = state
            receipt['desktop'] = True
            if interaction:
                receipt['interaction'] = True
        else:
            receipt['phases'] = run_egress(root, 'amd64')
    return receipt | {'cleaned': True}


def run_egress(root, architecture):
    sys.path.insert(0, str(root / 'tools'))
    import check_egress_lab as lab
    if lab.ROOT != root or not empty_engine():
        raise ValueError('Unexpected lab source or engine')
    images = root / 'images'
    for name, digest in lab.offline.pins(architecture)[2].items():
        (images / digest).rename(images / name)
    values = lab.read_env(root / '.env.example')
    values.update(EGRESS_MODE='shadowsocks', EGRESS_SERVER_IP=lab.PROXY, DNS_UPSTREAM_IP='192.0.2.11',
                  SS_PASSWORD='AAAAAAAAAAAAAAAAAAAAAA==')
    folder = root / '.harbor'
    folder.mkdir()
    lab.configurations(folder, values)
    phases = []
    networks = set(docker('network', 'ls', '-q', '--no-trunc').splitlines())
    with ExitStack() as cleanup:
        tags = lab.offline.load_images(root, images, values, lab_docker, lambda step: None, architecture)
        cleanup.callback(docker, 'image', 'rm', *tags.values())
        lab.run_trial(tags, folder, values, cleanup, lab_docker, phases.append)
    if (phases != PHASES or not empty_engine()
            or networks != set(docker('network', 'ls', '-q', '--no-trunc').splitlines())):
        raise ValueError('Trial or cleanup incomplete')
    return phases


def dns_rejections(firewall):
    rules = docker('exec', firewall, 'iptables', '-nvxL', 'OUTPUT', '--line-numbers')
    matches = [line.split() for line in rules.splitlines() if line.split()[:1] == ['2']]
    if len(matches) != 1 or matches[0][3:5] != ['REJECT', 'tcp'] or 'dpt:53' not in matches[0]:
        raise ValueError('Missing direct DNS rejection')
    return int(matches[0][1])


def firewall_trial(image, source):
    with ExitStack() as cleanup:
        def create(*args):
            identifier = docker('create', '--pull=never', *args)
            if not re.fullmatch('[a-f0-9]{64}', identifier):
                raise ValueError('Unexpected trial container')
            cleanup.callback(docker, 'rm', '-f', identifier)
            return identifier

        builder = create('--network=none', image, 'sh', '-ec',
                         'apk add --no-network --repositories-file /dev/null /tmp/*.apk; cp /tmp/*.sh /')
        docker('cp', '-', builder + ':/tmp', payload=source)
        docker('start', '-a', builder)
        if docker('inspect', '--format', '{{.State.ExitCode}}', builder) != '0':
            raise ValueError('Firewall build failed')
        built = docker('commit', builder)
        if not re.fullmatch('sha256:[a-f0-9]{64}', built):
            raise ValueError('Unexpected trial image')
        cleanup.callback(docker, 'image', 'rm', '--no-prune', built)
        firewall = create('--network=bridge', '--cap-drop=ALL', '--cap-add=NET_ADMIN',
                          '--security-opt=no-new-privileges', '--publish=127.0.0.1:3001:3001',
                          '--env=EGRESS_SERVER_IP=192.0.2.10', '--env=EGRESS_SERVER_PORT=28443',
                          built, 'sh', '/start.sh')
        docker('start', firewall)
        if docker('port', firewall) != '3001/tcp -> 127.0.0.1:3001':
            raise ValueError('Unexpected published endpoint')
        docker('exec', firewall, 'sh', '-ec',
               'for attempt in 1 2 3 4 5; do sh /check.sh && exit 0; sleep 1; done; exit 1')
        marker = os.urandom(16).hex()
        client = create('--network=container:' + firewall, '--read-only', '--user=65534:65534',
                        '--cap-drop=ALL', '--security-opt=no-new-privileges', '--pids-limit=32', '--memory=64m',
                        image, 'sh', '-ec', 'printf %s "$1" | timeout 20 nc -l -p 3001 >/dev/null', 'trial', marker)
        docker('start', client)
        namespace = docker('exec', firewall, 'readlink', '/proc/self/ns/net')
        if not namespace or docker('exec', client, 'readlink', '/proc/self/ns/net') != namespace:
            raise ValueError('Network namespace mismatch')
        before = dns_rejections(firewall)
        docker('exec', client, 'sh', '-ec', 'if timeout 2 nc 127.0.0.1 53 </dev/null; then exit 1; fi')
        if dns_rejections(firewall) <= before:
            raise ValueError('No direct DNS rejection observed')
        docker('exec', firewall, 'sh', '/check.sh')
        print(json.dumps({'port': 3001, 'digest': hashlib.sha256(marker.encode()).hexdigest()}), flush=True)
        if docker('wait', client) != '0':
            raise ValueError('No loopback connection')


def container_trial(stream, tag, expected, identity, manifest, firewall=False):
    payload = stream.read(8 * 1024**2 + 1)
    if (not re.fullmatch('agent-harbor/trial:[0-9a-f]{32}', tag) or not 0 < len(payload) <= 8 * 1024**2
            or hashlib.sha256(payload).hexdigest() != expected
            or not all(re.fullmatch('sha256:[0-9a-f]{64}', value) for value in (identity, manifest))):
        raise ValueError('Invalid trial payload')
    if firewall:
        length = int.from_bytes(payload[:4], 'big')
        if not 0 < length < len(payload) - 4:
            raise ValueError('Missing firewall payload')
        source = payload[4 + length:]
        payload = payload[4:4 + length]
    if not empty_engine():
        return 'engine_not_empty'
    docker('load', '--quiet', payload=payload)
    inspect = ('image', 'inspect', '--format', '{{.Id}}', tag)
    image = docker(*inspect)
    if image not in (identity, manifest):
        raise ValueError('Unconfirmed loaded image')
    try:
        status = docker('run', '--pull=never', '--rm', '--network=none', '--read-only', '--cap-drop=ALL',
                        '--security-opt=no-new-privileges', '--user=65534:65534', '--pids-limit=32', '--memory=64m',
                        image, 'sh', '-ec', 'test "$(ls /sys/class/net)" = lo; '
                        'grep -Eq "^[^ ]+ / [^ ]+ ro," /proc/self/mounts; cat /proc/self/status')
        fields = dict(line.split(':', 1) for line in status.splitlines() if ':' in line)
        if (fields.get('Uid', '').split() != ['65534'] * 4 or fields.get('NoNewPrivs', '').strip() != '1'
                or fields.get('Seccomp', '').strip() != '2' or int(fields.get('CapEff', '1'), 16) != 0
                or int(fields.get('CapBnd', '1'), 16) != 0):
            raise ValueError('Isolation checks failed')
        if firewall:
            firewall_trial(image, source)
    finally:
        if docker(*inspect) == image:
            docker('image', 'rm', '--no-prune', tag)
    if not empty_engine():
        raise ValueError('Cleanup not confirmed')
    return 'isolated_and_removed'


def loopback_trial(port=3001):
    marker = os.urandom(32)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', port))
        listener.listen(1)
        listener.settimeout(10)
        print(json.dumps({'port': listener.getsockname()[1], 'digest': hashlib.sha256(marker).hexdigest()}), flush=True)
        connection, _ = listener.accept()
        with connection:
            connection.settimeout(2)
            connection.sendall(marker)


def expire(signum, frame):
    raise TimeoutError('Trial time limit')


if __name__ == '__main__':
    wake = sys.argv[1:2] == ['--wake']
    if wake:
        sys.argv.pop(1)
    container = len(sys.argv) == 6 and sys.argv[1] in ('--container', '--firewall')
    session = (len(sys.argv) in (3, 4) and sys.argv[1] in ('--create', '--resume', '--connected-create', '--connected-resume')
               and sys.argv[3:] in ([], ['save'], ['reuse']))
    if wake and not session:
        raise SystemExit(2)
    egress = len(sys.argv) == 3 and sys.argv[1] in ('--egress-lab', '--desktop', '--preview', '--interaction', '--chrome')
    recovery = len(sys.argv) == 3 and sys.argv[1] == '--recovery'
    if container or egress or session or recovery or sys.argv[1:] in (['--trial'], ['--loopback']):
        import signal
        loopback = sys.argv[1:] == ['--loopback']
        signal.signal(signal.SIGALRM, expire)
        signal.alarm(30 if loopback else 1200 if egress or session else 600)
        if wake:
            wait_for_engine()
        else:
            require_engine()
        if container:
            print(container_trial(sys.stdin.buffer, *sys.argv[2:], firewall=sys.argv[1] == '--firewall'))
            raise SystemExit(0)
        if loopback:
            loopback_trial()
            raise SystemExit(0)
        parent = Path('/var/tmp')
        if parent.resolve() != parent or parent.stat().st_dev != Path('/').stat().st_dev:
            raise SystemExit(1)
        if recovery:
            print(json.dumps(workspace_session(None, parent, sys.argv[2], 'recovery')))
        elif session:
            os.umask(0o077)
            print(json.dumps(workspace_session(sys.stdin.buffer, parent, sys.argv[2], sys.argv[1].split('-')[-1],
                                               connected=sys.argv[1].startswith('--connected-'),
                                               cache=sys.argv[3] if len(sys.argv) == 4 else None)))
        elif egress:
            seconds = {'--desktop': 20, '--preview': 120, '--interaction': 180, '--chrome': 20}.get(sys.argv[1])
            print(json.dumps(egress_trial(sys.stdin.buffer, parent, sys.argv[2], seconds,
                                          interaction=sys.argv[1] == '--interaction', chrome=sys.argv[1] == '--chrome')))
        else:
            print(json.dumps(rehearse(sys.stdin.buffer, parent)))
    else:
        print(json.dumps(probe(sys.argv[1:] == ['--engine'])))
