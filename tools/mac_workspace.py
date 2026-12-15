"""Manage one experimental Apple Silicon workspace without sharing the Mac home directory."""
import argparse
from contextlib import ExitStack
import fcntl
import io
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time

import harbor
import change_egress
import desktop_viewer
import mac_dashboard
import bundle_check
import offline
import package_release
import private_export
import private_check
import probe_host
from prepare import read_env

ROOT = Path(__file__).resolve().parents[1]
COLIMA = Path.home() / '.colima'
STATE = Path.home() / '.agent-harbor-mac'
GUEST = 'cd "$HOME/harbor-local/project" && '
START = ['--activate=false', '--template=false', '--ssh-config=false', '--vm-type', 'vz',
         '--vz-rosetta=false', '--cpus', '3', '--memory', '4', '--disk', '28', '--root-disk', '26',
         '--mount', 'none', '--port-forwarder', 'none', '--ssh-agent=false', '--binfmt=false']
BOOTSTRAP = 'exec python3 -I -B -c ' + shlex.quote((ROOT / 'tools/guest_import.py').read_text())
IMPORT = BOOTSTRAP + ' import'


class Error(Exception):
    pass


class GuestTimeout(Error):
    reason = 'timeout'


class OpenError(Error):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def colima_blocker(state):
    try:
        version = subprocess.check_output(['colima', 'version'], text=True, stdin=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, env=environment(state), timeout=8)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return 'colima_unconfirmed'
    if not version.startswith('colima version 0.10.3\n'):
        return 'colima_incompatible'
    return None


class EgressError(Error):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def setup_dialog(replacing=False, prepared=None, recovery=None):
    defaults = read_env(ROOT / '.env.example')
    visible = {key: defaults[key] for key in ('EGRESS_SERVER_PORT', 'DNS_UPSTREAM_IP', 'DNS_UPSTREAM_PORT', 'SANDBOX_TZ')}
    if replacing:
        del visible['SANDBOX_TZ']
    command = ['/usr/bin/osascript', '-l', 'JavaScript', str(ROOT / 'mac/Setup.js'), json.dumps(visible)]
    if replacing:
        command.append('replace')
    elif recovery:
        command.append(recovery)
    elif prepared:
        command.append('prepared')
    result = subprocess.run(command,
                            stdin=subprocess.DEVNULL, capture_output=True, check=True)
    selection = json.loads(result.stdout)
    if selection is None:
        if replacing or recovery:
            return None
        raise OpenError('cancelled', '已取消，未创建客机。')
    if replacing:
        return egress_payload(selection)
    if recovery == 'configure':
        selection = {'values': selection}
    elif prepared:
        selection = {'folder': str(prepared), 'values': selection}
    if not isinstance(selection, dict) or (recovery != 'configure' and not isinstance(selection.get('folder'), str)):
        raise Error('没有选择离线包目录。')
    folder = None if recovery == 'configure' else Path(selection['folder'])
    values = selection.get('values')
    if folder is not None and (not folder.is_absolute() or not folder.is_dir()):
        raise Error('请选择有效的离线包目录。')
    if not isinstance(values, dict) or values.keys() != visible.keys() | {'EGRESS_SERVER_IP', 'SS_PASSWORD', 'EXPECTED_EGRESS_IP'}:
        raise Error('配置字段异常，未创建客机。')
    try:
        harbor.validate(defaults | values)
    except harbor.Failure as error:
        raise OpenError('configuration', str(error)) from error
    return folder.resolve() if folder else None, json.dumps(values).encode()


def egress_payload(values):
    if (not isinstance(values, dict) or values.keys() != change_egress.FIELDS
            or not all(isinstance(value, str) for value in values.values())):
        raise Error('出口字段错误，未提交变更。')
    try:
        harbor.validate(read_env(ROOT / '.env.example') | values)
    except harbor.Failure as error:
        raise Error('出口参数无效，未提交变更。') from error
    return json.dumps(values).encode()


def keyring_reply(request):
    match = re.fullmatch(rb'(create|unlock) ([0-9a-f]{32})\n', request)
    if not match:
        raise Error('无法识别钥匙串请求，已停止交互。')
    answer = None
    try:
        result = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', str(ROOT / 'mac/Keyring.js'),
                                 match[1].decode()], stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=300)
        value = json.loads(result.stdout)
        if isinstance(value, str) and value.strip() and len(value.encode()) <= 1024 and not re.search(r'[\0\r\n]', value):
            answer = value
    except (KeyboardInterrupt, OSError, subprocess.SubprocessError, ValueError):
        pass
    if answer is None:
        print('已取消或无法安全输入密码，未解锁 Claude。', file=sys.stderr)
    return match[2] + b' ' + json.dumps(answer).encode() + b'\n'


class DesktopSession:
    def __init__(self, panel, port, certificate, browser):
        self.panel = panel
        self.port = port
        self.certificate = certificate
        self.browser = browser

    def reopen(self, *, isolated=False):
        if isolated:
            return self.browser and desktop_viewer.launch(self.port, self.certificate, self.panel)
        try:
            if (not self.browser or self.panel.poll() is not None or local_certificate(self.port) != self.certificate
                    or self.panel.poll() is not None):
                return False
            subprocess.run(['/usr/bin/open', f'https://127.0.0.1:{self.port}/'], check=True, timeout=10)
            return True
        except (OSError, subprocess.SubprocessError):
            return False

    def receive(self):
        request = self.panel.stdout.readline(80)
        if not request:
            return False
        if request == b'busy\n':
            return 'busy'
        self.panel.stdin.write(keyring_reply(request))
        self.panel.stdin.flush()
        return True

    def disconnect(self):
        self.panel.stdin.write(b'stop\n')
        self.panel.stdin.flush()
        while True:
            result = self.receive()
            if result == 'busy':
                return False
            if not result:
                return True


def dialog_loop(session):
    while True:
        try:
            if not session.receive():
                return
        except KeyboardInterrupt:
            if session.disconnect():
                return
            print('应用仍在运行，请先保存工作并正常退出应用。', flush=True)


def bundle_files(folder):
    if not folder.is_absolute() or folder.resolve() != folder or folder.is_relative_to(ROOT):
        raise Error('请使用项目外的离线目录绝对路径。')
    return bundle_check.verified_files(folder, 'arm64', 'desktop')


def transfer(stream, files, backup=None):
    with tarfile.open(fileobj=stream, mode='w|', bufsize=1024 * 1024) as archive:
        for name, data, mode in package_release.public_files(ROOT):
            entry = tarfile.TarInfo('project/' + name)
            entry.size, entry.mode = len(data), mode
            archive.addfile(entry, io.BytesIO(data))
        for name, path in files.items():
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as source:
                entry = tarfile.TarInfo('images/' + name)
                entry.size, entry.mode = os.fstat(source.fileno()).st_size, 0o600
                archive.addfile(entry, source)
        if backup is not None:
            path, verified = backup
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
                current = os.fstat(source.fileno())
                if (not os.path.samestat(current, verified) or current.st_ctime_ns != verified.st_ctime_ns
                        or not re.fullmatch(r'harbor-private-[0-9a-f]{64}\.tar', path.name)):
                    raise Error('备份已变化，停止传输。')
                entry = tarfile.TarInfo(path.name)
                entry.size, entry.mode = current.st_size, 0o600
                archive.addfile(entry, source)


def environment(state):
    env = {key: os.environ[key] for key in ('HOME', 'USER', 'TMPDIR', 'PATH', 'TERM', 'LANG') if key in os.environ}
    env['DOCKER_CONFIG'] = str(state / 'docker')
    return env


def inventory(env):
    output = subprocess.check_output(['colima', 'list', '--json'], env=env, text=True, timeout=30, stdin=subprocess.DEVNULL)
    entries = [json.loads(line) for line in output.splitlines() if line.strip()]
    return {entry['name']: entry['status'] for entry in entries}


def local_certificate(port):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection(('127.0.0.1', port), timeout=3) as connection:
        with context.wrap_socket(connection) as session:
            return ssl.DER_cert_to_PEM_cert(session.getpeercert(binary_form=True)).strip()


def public_key(line):
    fields = line.split()
    if len(fields) < 2 or fields[0] != 'ssh-ed25519' or not re.fullmatch('[A-Za-z0-9+/=]+', fields[1]):
        raise Error('客机公钥格式无效。')
    return ' '.join(fields[:2])


class Workspace:
    def __init__(self, state, profile):
        if not re.fullmatch('harbor-[a-f0-9]{12}', profile):
            raise Error('工作空间标识异常。')
        self.state = state
        self.profile = profile
        self.env = environment(state)
        self.config = COLIMA / profile / 'colima.yaml'
        self.ssh_config = COLIMA / '_lima' / ('colima-' + profile) / 'ssh.config'

    def ssh(self, command, terminal=False, port=None):
        args = ['/usr/bin/ssh', '-F', str(self.ssh_config), '-tt' if terminal else '-T',
                '-o', 'ControlMaster=no', '-o', 'ControlPath=none', '-o', 'BatchMode=yes',
                '-o', 'ConnectTimeout=10', '-o', 'ForwardAgent=no', '-o', 'StrictHostKeyChecking=yes',
                '-o', 'NoHostAuthenticationForLocalhost=no', '-o', 'HostKeyAlias=' + self.profile,
                '-o', 'UserKnownHostsFile=' + str(self.state / 'known_hosts')]
        if port is not None:
            args.extend(['-o', 'ExitOnForwardFailure=yes', '-L', f'127.0.0.1:{port}:127.0.0.1:3001'])
        return [*args, 'lima-colima-' + self.profile, command]

    def guest(self, command, **kwargs):
        return subprocess.run(self.ssh(command), env=self.env, check=True, stdin=subprocess.DEVNULL, **kwargs)

    def create(self):
        if self.profile in inventory(self.env) or self.config.parent.exists() or self.ssh_config.parent.exists():
            raise Error('拒绝接管已有客机。')
        subprocess.run(['colima', 'start', '-p', self.profile, *START], check=True, env=self.env, stdin=subprocess.DEVNULL)
        public = self.bootstrap('set -eu; umask 077; mkdir .harbor-identity; '
                                'ssh-keygen -q -t ed25519 -N "" -f .harbor-identity/identity; '
                                'cat .harbor-identity/identity.pub')
        with (self.state / 'signers').open('x') as signers:
            signers.write(f'{self.profile} {public_key(public)}\n')
        with (self.state / 'config.sha256').open('x') as digest:
            digest.write(offline.digest(self.config))

    def bootstrap(self, command):
        return subprocess.check_output(['colima', 'ssh', '-p', self.profile, '--', 'bash', '-c', command],
                                       text=True, env=self.env, stdin=subprocess.DEVNULL, timeout=30)

    def authenticate(self):
        nonce = secrets.token_hex(32)
        proof = self.bootstrap('set -eu; key=$(cut -d" " -f1,2 /etc/ssh/ssh_host_ed25519_key.pub); '
                               'echo "$key"; printf "%s\\n" ' + nonce + ' "$key" | '
                               'ssh-keygen -q -Y sign -n harbor-local -f .harbor-identity/identity')
        first, signature = proof.split('\n', 1)
        key = public_key(first)
        with tempfile.NamedTemporaryFile(dir=self.state) as output:
            output.write(signature.encode())
            output.flush()
            result = subprocess.run(['/usr/bin/ssh-keygen', '-Y', 'verify', '-f', str(self.state / 'signers'),
                                     '-I', self.profile, '-n', 'harbor-local', '-s', output.name],
                                    input=f'{nonce}\n{key}\n', text=True, capture_output=True, timeout=10)
        if result.returncode:
            raise OpenError('identity', '客机身份签名不匹配，拒绝连接。')
        with tempfile.NamedTemporaryFile(dir=self.state, mode='w') as hosts:
            hosts.write(f'{self.profile} {key}\n')
            hosts.flush()
            os.link(hosts.name, hosts.name + '.ready')
            os.replace(hosts.name + '.ready', self.state / 'known_hosts')

    def pinned_status(self):
        status = inventory(self.env).get(self.profile)
        if status not in ('Running', 'Stopped') or offline.digest(self.config) != (self.state / 'config.sha256').read_text():
            raise OpenError('identity', '客机不存在或配置已改变，不会重建或接管。')
        return status

    def first_boot(self):
        self.create()
        try:
            if not self.check():
                raise Error('新建客机意外停止，未导入工作空间。')
            return
        except GuestTimeout:
            print('首次连接超时，正在核对空白客机与系统初始化状态…', flush=True)
        if self.pinned_status() != 'Running':
            raise Error('首次启动状态已改变，未执行恢复。')
        self.authenticate()
        probe = ('set -eu; test "$(pwd)" = "$HOME"; test ! -e harbor-local; test ! -L harbor-local; '
                 'staging=$(find . -maxdepth 1 -name ".harbor-import.*" -print -quit); test -z "$staging"; '
                 'test "$(systemctl is-failed cloud-final.service)" = failed; '
                 'test "$(systemctl show cloud-final.service -p SubState --value)" = failed; '
                 'containers=$(docker ps -aq); test -z "$containers"; '
                 'test "$(docker version --format \'{{.Server.Version}} {{.Server.Arch}}\')" = "29.5.2 arm64"; '
                 'echo empty-failed-boot')
        try:
            recovery = self.bootstrap(probe)
        except (subprocess.SubprocessError, OSError) as error:
            raise Error('无法确认空白客机初始化失败，未重启。请检查 status。') from error
        if recovery != 'empty-failed-boot\n' or self.pinned_status() != 'Running':
            raise Error('空白客机状态不匹配，未执行恢复。')
        print('空白客机初始化失败，正在重启一次并重新验证身份，不会删除数据。', flush=True)
        subprocess.run(['colima', 'stop', self.profile], env=self.env, check=True, stdin=subprocess.DEVNULL, timeout=120)
        if self.pinned_status() != 'Stopped':
            raise Error('未确认客机已停止，不继续启动。')
        self.check(start=True)

    def check(self, start=False):
        if self.pinned_status() == 'Stopped':
            if not start:
                return False
            subprocess.run(['colima', 'start', '-p', self.profile, '--activate=false', '--save-config=false'],
                           env=self.env, check=True, stdin=subprocess.DEVNULL)
        self.authenticate()
        try:
            self.guest('test "$(uname -m)" = aarch64 && ! grep -Eq " - (virtiofs|9p) " /proc/self/mountinfo && '
                       'test "$(docker version --format \'{{.Server.Version}} {{.Server.Arch}}\')" = "29.5.2 arm64"', timeout=30)
        except subprocess.TimeoutExpired as error:
            raise GuestTimeout(f'客机 {self.profile} 身份已确认，但 SSH 会话或 Docker 检查超时。请检查客机启动状态，未继续操作。') from error
        return True

    def recovery_stage(self):
        command = BOOTSTRAP + ' inspect ' + offline.digest(ROOT / 'checksums.sha256')
        output = self.guest(command, capture_output=True, timeout=30).stdout
        if output not in (b'import\n', b'configure\n', b'install\n'):
            raise Error('未确认安装阶段，请保留现场。')
        return output.decode().strip()

    def install(self, files, stdin, configuration=None, backup=None):
        present = self.guest('test ! -L harbor-local || exit 1; if test -d harbor-local; then echo present; fi',
                             capture_output=True, timeout=30).stdout == b'present\n'
        if not present:
            if files is None:
                raise Error('客机导入目录已变化，未继续安装。')
            print('正在传输校验过的模板和 ARM64 离线包…', flush=True)
            command = BOOTSTRAP + ' restore ' + offline.digest(ROOT / 'checksums.sha256') if backup else IMPORT
            with subprocess.Popen(self.ssh(command), env=self.env, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
                with process.stdin as stream:
                    transfer(stream, files, backup)
                if process.wait():
                    raise Error('导入失败，请先检查客机状态。')
        self.guest(GUEST + 'test "$(sha256sum checksums.sha256 | cut -d" " -f1)" = ' + offline.digest(ROOT / 'checksums.sha256')
                   + ' && ./harbor doctor --static --json')
        self.guest(GUEST + 'python3 tools/bundle_check.py --arch arm64 --profile desktop "$HOME/harbor-local/images"',
                   capture_output=True, timeout=180)
        if backup:
            marker = self.guest('cat harbor-local/restored.sha256', capture_output=True, timeout=10).stdout
            if marker != backup[0].stem.removeprefix('harbor-private-').encode() or self.recovery_stage() != 'install':
                raise Error('未确认客机中的恢复记录。')
        elif configuration is not None:
            command = GUEST + 'test ! -e .env && ./harbor init --stdin --json'
            subprocess.run(self.ssh(command), env=self.env, input=configuration, capture_output=True, check=True, timeout=60)
        elif files is None:
            self.guest(GUEST + 'test -f .env && test ! -L .env', timeout=10)
        else:
            command = GUEST + 'if ! test -e .env; then ./harbor init' + (' --stdin --json' if stdin else '') + '; fi'
            subprocess.run(self.ssh(command, terminal=not stdin), env=self.env, check=True)
        self.guest(GUEST + './harbor install --experimental-arm64 --offline "$HOME/harbor-local/images" --json')

    def change_egress(self, payload):
        operation = 'restore' if payload is None else 'replace'
        command = GUEST + 'exec python3 tools/change_egress.py ' + operation
        result = subprocess.run(self.ssh(command), env=self.env, input=payload or b'', capture_output=True, timeout=480)
        if result.returncode or result.stdout != b'local-ready\n':
            raise Error('出口操作未确认。请刷新状态，若切换中断，请先恢复上次出口。')
        self.ready()
        print('本地检查通过。请单独检查公网出口后再登录。')

    def check_egress(self):
        result = subprocess.run(self.ssh(GUEST + './harbor doctor --experimental-arm64 --egress --json'),
                                env=self.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=210)
        if result.returncode not in (0, 1):
            raise Error('无法连接客机完成出口检查。')
        report = json.loads(result.stdout)
        if not isinstance(report, dict):
            raise Error('客机诊断结果格式异常。')
        checks = report.get('checks', {})
        if report.get('command') != 'doctor' or report.get('mode') != 'egress' or not isinstance(checks, dict):
            raise Error('未完成出口检查。请确认客机版本、部署和服务状态。')
        if checks.get('network_probes_allowed') is False:
            raise EgressError('local', '本地隔离检查未通过，已跳过公网探测。')
        if checks.get('direct_public_blocked') is not True or checks.get('direct_drop_observed') is not True:
            raise EgressError('direct', '未确认直连被阻止，请勿登录。检查防火墙和工作空间版本。')
        if checks.get('proxy_returns_public_ipv4') is not True:
            raise EgressError('proxy', '代理未返回有效公网 IPv4。请核对代理配置、DNS 和连通性。')
        if checks.get('expected_public_egress', True) is not True:
            raise EgressError('mismatch', '代理出口与预期 IPv4 不一致，请勿登录。')
        if result.returncode or report.get('ok') is not True or checks.get('egress') is not True or not all(
                value is True for value in checks.values()):
            raise Error('出口检查未完整通过，请勿登录。')
        return 'matched' if 'expected_public_egress' in checks else 'unspecified'

    def local_probe(self):
        result = subprocess.run(self.ssh(GUEST + './harbor doctor --experimental-arm64 --local --json && '
                                         'docker exec -u abc sandbox-webtop /usr/bin/python3 '
                                         '/opt/agent-harbor/notifications/manage.py status'),
                                env=self.env, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        if result.returncode == 255:
            raise Error('客机连接中断。')
        if result.returncode:
            return False
        diagnostic, desktop = map(json.loads, result.stdout.splitlines())
        return (isinstance(diagnostic, dict) and isinstance(desktop, dict)
                and diagnostic.get('mode') == 'local' and diagnostic.get('ok') is True
                and desktop.get('desktop_ready') is True)

    def start_services(self):
        result = subprocess.run(self.ssh(GUEST + './harbor start --experimental-arm64 --json'),
                                env=self.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
        if result.returncode not in (0, 1):
            raise OpenError('unconfirmed', '无法确认启动结果，请先核对状态。')
        report = json.loads(result.stdout)
        if not isinstance(report, dict) or report.get('command') != 'start':
            raise OpenError('unconfirmed', '无法确认启动结果，请先核对状态。')
        if (not result.returncode and report.get('ok') is True
                and report.get('services') == dict.fromkeys(harbor.SERVICES, 'running')):
            return
        if result.returncode == 1 and report.get('ok') is False:
            reason = report.get('error')
            if reason == 'native_firewall':
                raise OpenError('firewall', '防火墙未就绪或规则不符，已停止后续启动。')
            if reason in ('native_policy', 'integrity', 'drift', 'changed'):
                raise OpenError('policy', '工作空间版本或隔离配置不匹配，请保留原环境。')
            if reason in ('native_start', 'incomplete', 'startup'):
                raise OpenError('services', '底座启动未完成，请检查整组服务的状态。')
        raise OpenError('unconfirmed', '无法确认启动结果，请先核对状态。')

    def ready(self):
        deadline = time.monotonic() + 90
        while True:
            if self.local_probe():
                return
            if time.monotonic() >= deadline:
                raise OpenError('desktop', '桌面未通过本机检查，未开放入口。')
            time.sleep(2)

    def display(self, port, browser, links, dialog=False, manager=None):
        expected = self.guest('openssl s_client -connect 127.0.0.1:3001 </dev/null 2>/dev/null | openssl x509',
                              text=True, capture_output=True, timeout=10).stdout.strip()
        panel = GUEST + 'exec python3 tools/native_panel.py --persistent-profile --offline "$HOME/harbor-local/images"'
        if links:
            panel += ' --allow-links'
        options = {}
        if dialog:
            for _ in package_release.public_files(ROOT):
                pass
            panel += ' --mac-dialog'
            options.update(stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True, bufsize=0)
        with subprocess.Popen(self.ssh(panel, terminal=not dialog, port=port), env=self.env, **options) as process:
            try:
                for attempt in range(50):
                    if process.poll() is not None:
                        raise OpenError('connection', '启动器未连接，请检查已有会话和端口。')
                    try:
                        certificate = local_certificate(port)
                    except OSError:
                        time.sleep(0.2)
                        continue
                    if certificate != expected:
                        raise OpenError('certificate', '本机入口证书与客机不一致。')
                    if self.guest(GUEST + 'if test -S .harbor/native-panel/launch.sock; then echo ready; fi',
                                  capture_output=True, timeout=10).stdout == b'ready\n':
                        break
                    time.sleep(0.2)
                else:
                    raise OpenError('connection', '面板未就绪。')
                url = f'https://127.0.0.1:{port}/'
                print('本机桌面：' + url, flush=True)
                if browser:
                    subprocess.run(['/usr/bin/open', url], check=True)
                if dialog:
                    session = DesktopSession(process, port, expected, browser)
                    if manager:
                        mac_dashboard.manage(manager, execute, Error, session)
                    else:
                        dialog_loop(session)
                if process.wait():
                    raise Error('本机入口断开，请先检查工作空间状态。')
            finally:
                if process.poll() is None:
                    process.terminate()


def execute(args):
    if platform.system() != 'Darwin' or platform.machine() != 'arm64' or not os.getuid():
        raise Error('仅适用于 Apple Silicon Mac 的普通用户。')
    state = args.state_dir
    if (state.resolve() != state or state.is_relative_to(ROOT) or not re.fullmatch(r'/[\w./-]+', str(state))):
        raise Error('状态目录须为项目外的独立绝对路径，不含链接或空格。')
    if args.action == 'dashboard':
        for _ in package_release.public_files(ROOT):
            pass
        return mac_dashboard.manage(args, execute, Error)
    if args.action == 'diagnose':
        exists = state.exists()
        blockers = probe_host.mac_experiment()['blockers']
        if exists:
            blockers = [item for item in blockers if item != 'creation_disk_below_16_gib']
        if 'colima_missing' not in blockers:
            blocker = colima_blocker(state)
            if blocker:
                blockers.append(blocker)
        if not exists or blockers:
            return mac_dashboard.snapshot('unverified' if exists else 'absent') | {'blockers': blockers}
    if not state.exists() and args.action == 'status':
        print(json.dumps({'vm': 'absent'}))
        return
    configuration = None
    restoring = args.action == 'restore-backup'
    creating = args.action == 'create' or (args.action == 'open' and not state.exists()) or (restoring and not args.retry)
    if creating and state.exists():
        raise Error('状态目录已存在，拒绝覆盖。请检查 status。')
    if not creating and not state.exists():
        raise Error('没有已管理的本机工作空间。')
    managed = getattr(args, 'managed', False)
    if args.action == 'open' and not (managed and args.setup_dialog) and not sys.stdin.isatty():
        raise Error('打开工作空间需要交互终端。')
    for tool in ('colima', 'docker', 'ssh'):
        if not shutil.which(tool):
            raise Error('缺少本机工具：' + tool)
    if args.action != 'diagnose' and colima_blocker(state):
        raise Error('无法确认 Colima 0.10.3，请核对本机工具和版本。')
    if creating or restoring or args.action == 'resume':
        for _ in package_release.public_files(ROOT):
            pass
    if restoring:
        if not managed:
            raise Error('恢复需要在管理窗口单独确认。')
        with mac_dashboard.progress('check-backup'):
            info = args.archive.lstat()
            result = private_check.check(ROOT, args.archive, native=True)
            if result != 'verified':
                return result
            backup = (args.archive, info)
            restore_id = args.archive.stem.removeprefix('harbor-private-')
            if creating and shutil.disk_usage(Path.home()).free < 16 * 1024**3 + 2 * info.st_size:
                return 'space'
            if args.offline.is_relative_to(state) or args.archive.is_relative_to(args.offline):
                raise bundle_check.InvalidBundle('directory')
            files = bundle_files(args.offline)
        if not mac_dashboard.confirm_restore(args.retry):
            return None
    if creating:
        if shutil.disk_usage(Path.home()).free < 16 * 1024**3:
            raise Error('首次创建需要至少 16 GiB 可用空间。')
        if args.action == 'open':
            if args.setup_dialog:
                args.offline, configuration = setup_dialog(prepared=getattr(args, 'prepared', None))
            else:
                if input('将新建实验客机（3 CPU、4 GiB 内存），首次初始化需要网络。输入 YES 继续：') != 'YES':
                    raise Error('未创建客机。')
                args.offline = Path(input('已准备的 ARM64 离线包绝对路径：').strip()).expanduser().resolve()
        if not restoring:
            files = bundle_files(args.offline)
        state.mkdir(mode=0o700)
        (state / 'docker').mkdir(mode=0o700)
        (state / 'profile').write_text('harbor-' + secrets.token_hex(6))
    if state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        raise Error('本机状态目录必须私有。')
    workspace = Workspace(state, (state / 'profile').read_text())
    pending = state / 'installing.sha256'
    with (state / 'profile').open() as lock, ExitStack() as progress:
        if args.action == 'diagnose':
            busy = False
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                busy = True
            if not (state / 'config.sha256').is_file():
                return mac_dashboard.snapshot('unverified', busy)
        elif args.action not in ('status', 'check-egress', 'resources'):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        version = offline.digest(ROOT / 'checksums.sha256')
        if creating:
            with pending.open('x') as marker:
                marker.write(f'restore:{version}:{restore_id}' if restoring else version)
        elif pending.is_symlink() or pending.exists():
            record = pending.read_text() if not pending.is_symlink() and pending.is_file() else ''
            recovery = re.fullmatch(f'restore:{version}:([0-9a-f]{{64}})', record)
            matches = record == version
            if args.action == 'diagnose':
                vm = workspace.pinned_status().lower()
                stage = 'installing' if busy else 'restore_pending' if recovery else 'interrupted'
                return mac_dashboard.snapshot(vm, busy) | {'installation': stage if matches or recovery else 'version_mismatch'}
            if restoring:
                if not recovery or recovery[1] != restore_id:
                    raise Error('仅允许继续原备份的恢复。')
            elif args.action not in ('status', 'stop') and (not matches or args.action != 'resume'):
                raise Error('首次安装未结束，请使用原版启动器核对状态后继续安装。')
        elif restoring or (managed and args.action == 'resume'):
            raise Error('未找到对应的首次安装记录。')
        if args.action == 'change-egress':
            if managed:
                configuration = setup_dialog(replacing=True)
                if configuration is None:
                    return False
            else:
                raw = sys.stdin.buffer.read(4097)
                if len(raw) > 4096:
                    raise Error('出口配置过长。')
                configuration = egress_payload(json.loads(raw))
        if managed:
            progress.enter_context(mac_dashboard.progress('create' if creating and not restoring else args.action))
        if creating:
            print('新建专用客机：' + workspace.profile + '。Colima 初始化系统可能需要联网，请等待。', flush=True)
            workspace.first_boot()
        if args.action == 'status' and not (state / 'config.sha256').is_file():
            print(json.dumps({'vm': 'unverified', 'profile': workspace.profile}))
            return
        if not creating and not workspace.check(start=args.action in ('open', 'resume', 'restore-backup')):
            if restoring:
                raise Error('恢复客机未就绪。')
            if args.action == 'diagnose':
                return mac_dashboard.snapshot('stopped', busy)
            if args.action in ('check-egress', 'resources', 'change-egress', 'restore-egress', 'backup'):
                raise Error('客机已停止，请先打开工作空间。')
            print(json.dumps({'vm': 'stopped', 'profile': workspace.profile}))
            return
        if args.action == 'backup':
            try:
                private_export.receive(workspace, args.destination, state)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                raise Error('未确认导出。请检查工作空间状态、版本、目录权限和两端磁盘空间。服务可能已停止。') from error
            if not managed:
                print('私有备份已校验并导出，桌面服务已停止，客机仍在运行。')
            return True
        if args.action in ('change-egress', 'restore-egress'):
            workspace.change_egress(configuration)
            return True
        if args.action == 'check-egress':
            return workspace.check_egress()
        if args.action == 'resources':
            try:
                count = mac_dashboard.RESOURCE_SAMPLES if managed else args.samples
                command = GUEST + f'./harbor resources --experimental-arm64 --samples {count} --json'
                if managed:
                    return workspace.guest(command, capture_output=True, timeout=60).stdout
                workspace.guest(command, timeout=180)
            except subprocess.CalledProcessError as error:
                raise Error('资源采样未完成，请检查 status，确认应用未中途退出且客机支持原生采样。') from error
            return
        if creating or restoring or args.action == 'resume':
            if not creating and not restoring:
                stage = workspace.recovery_stage()
                files = None
                if managed and stage != 'install':
                    progress.close()
                    selection = setup_dialog(recovery=stage)
                    if selection is None:
                        return
                    args.offline, configuration = selection
                    if workspace.recovery_stage() != stage:
                        raise Error('安装阶段已变化，请重新检查。')
                    progress.enter_context(mac_dashboard.progress('resume'))
                if stage == 'import' or (stage == 'configure' and not managed):
                    files = bundle_files(args.offline)
            if restoring:
                stage = workspace.recovery_stage()
                if stage not in ('import', 'install') or (creating and stage != 'import'):
                    raise Error('客机不是空白或已恢复状态。')
                workspace.install(files if stage == 'import' else None, False, backup=backup)
            else:
                workspace.install(files, args.stdin, configuration)
            del configuration
            pending.unlink(missing_ok=True)
            workspace.ready()
            if restoring:
                return 'ready'
            if args.action != 'open':
                print('本机工作空间就绪。双击 mac/Harbor.command 打开。')
                return
        if args.action == 'stop':
            workspace.guest(GUEST + './harbor stop --experimental-arm64 --json && active=$(docker ps -q) && test -z "$active"')
            subprocess.run(['colima', 'stop', workspace.profile], env=workspace.env, check=True)
            return
        result = subprocess.run(workspace.ssh(GUEST + './harbor status --experimental-arm64 --json'),
                                env=workspace.env, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        if result.returncode:
            if args.action == 'diagnose':
                return mac_dashboard.snapshot('running', busy)
            if args.action == 'status':
                print(json.dumps({'vm': 'running', 'profile': workspace.profile, 'workspace': 'unverified'}))
            raise Error('无法核验客机内工作空间。请检查首次安装是否完成。')
        status = json.loads(result.stdout)
        if args.action == 'diagnose':
            return mac_dashboard.snapshot('running', busy, status, workspace.local_probe)
        if args.action == 'status':
            print(json.dumps({'vm': 'running', 'profile': workspace.profile, 'workspace': status}))
            return
        if status.get('egress_change') == 'pending':
            if managed:
                return
            raise Error('出口切换中断，请先恢复上次出口。')
        if set(status['services'].values()) != {'running'}:
            workspace.start_services()
        workspace.ready()
        progress.close()
        workspace.display(args.port, not args.no_browser, args.allow_links, args.setup_dialog, args if managed else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=('create', 'resume', 'open', 'status', 'check-egress', 'resources', 'stop',
                                           'dashboard', 'diagnose', 'backup', 'change-egress', 'restore-egress'), nargs='?', default='open')
    parser.add_argument('--destination', type=Path, help='Existing private local folder for an unencrypted backup')
    parser.add_argument('--samples', type=int, metavar='1..30')
    parser.add_argument('--state-dir', type=Path, default=STATE)
    parser.add_argument('--offline', type=Path)
    parser.add_argument('--stdin', action='store_true', help='Read proxy JSON through standard input')
    parser.add_argument('--confirm', action='store_true', help='Confirm service interruption for backup or egress changes')
    parser.add_argument('--json', action='store_true', help='Return a redacted check-egress result')
    parser.add_argument('--setup-dialog', action='store_true', help='Use the Mac first-run configuration window')
    parser.add_argument('--port', type=int, default=33093)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--allow-links', action='store_true')
    args = parser.parse_args()
    if args.json and args.action != 'check-egress':
        parser.error('--json requires check-egress')
    if args.allow_links and args.action != 'open':
        parser.error('--allow-links requires open')
    if args.samples is not None and (args.action != 'resources' or not 1 <= args.samples <= 30):
        parser.error('--samples requires resources and a count from 1 to 30')
    if args.samples is None:
        args.samples = 3
    if args.setup_dialog and args.action != 'open':
        parser.error('--setup-dialog requires open')
    if not 1024 <= args.port <= 65535:
        parser.error('Expected a non-privileged port')
    if args.confirm != (args.action in ('backup', 'change-egress', 'restore-egress')):
        parser.error('Use --confirm only and always for backup, change-egress or restore-egress')
    if (args.destination is not None) != (args.action == 'backup'):
        parser.error('Only backup requires --destination DIRECTORY')
    if args.action == 'change-egress':
        if not args.stdin or args.offline or sys.stdin.isatty():
            parser.error('Use change-egress --confirm --stdin with a private input pipe')
    elif args.action in ('create', 'resume'):
        if not args.offline:
            parser.error('Use --offline DIRECTORY')
    elif args.stdin or args.offline:
        parser.error('Unexpected --stdin or --offline')
    os.umask(0o077)
    try:
        if args.action == 'diagnose':
            print(json.dumps(mac_dashboard.inspect_workspace(args, execute, Error)))
        elif args.json:
            report = mac_dashboard.egress_snapshot(args, execute, Error)
            passed = report['egress'] == 'passed'
            print(json.dumps({'schema': 1, 'ok': passed, **report}))
            if not passed:
                parser.exit(1)
        elif args.action == 'check-egress':
            result = execute(args)
            print('代理公网 IPv4 可用，直连测试被阻止。' + ('预期出口匹配。' if result == 'matched' else '未指定预期出口。'))
        else:
            execute(args)
    except BlockingIOError:
        parser.exit(1, '启动器或管理操作仍在运行。先正常退出应用和启动器，再尝试停机。\n')
    except Error as error:
        parser.exit(1, str(error) + '\n')
    except (KeyboardInterrupt, EOFError, ValueError, OSError, KeyError, IndexError, subprocess.SubprocessError):
        parser.exit(1, '操作未完成。请核对离线包、权限和 status，不会自动重试或删除客机。\n')


if __name__ == '__main__':
    main()
