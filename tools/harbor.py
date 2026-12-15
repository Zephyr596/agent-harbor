"""Manage a single CPU deployment on the local Ubuntu host."""
import argparse
import fcntl
import getpass
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from prepare import prepare, read_env, render
import control
import acceptance
import offline
import launch_result
import probe_host
import private_check
import resources
import snapshot
import rollback
import verify
from verify import private_route

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ('firewall', 'singbox', 'webtop')
COMMANDS = {
    'acceptance': '比对独立验收机重启前后的数据和运行状态，不执行重启',
    'control': '在宿主机启动私有任务接口，默认只允许查询与诊断',
    'capabilities': '查看支持的命令和安装参数',
    'init': '仅准备私有配置，不启动服务',
    'install': '安装或继续当前 CPU 工作站部署',
    'status': '查看本目录三项容器状态',
    'resources': '只读采样工作空间容器的 CPU、内存和 Linux 整机内存',
    'start': '启动已有工作站',
    'stop': '停止本组容器，先保存工作',
    'doctor': '主机预检；可选静态、本机运行或完整网络验收',
    'open': '核对本机状态并显示私有访问地址',
    'app': '查看、安装、更新应用或离线回滚 Claude',
    'update': '仅更新指定应用到仓库锁定版本',
    'backup': '将已停机工作站复制到新的私有目录',
    'restore': '将私有快照恢复到新目录，不启动服务',
    'uninstall': '确认后只移除已停止的工作站容器，保留数据',
}
APP_ACTIONS = ('status', 'browser-check', 'install-chrome', 'install-claude', 'setup-keyring', 'update-claude', 'rollback-claude', 'abort-rollback')
FIELDS = {
    'EGRESS_SERVER_IP': '代理 IPv4', 'EGRESS_SERVER_PORT': '代理 TCP 端口',
    'SS_PASSWORD': '代理密钥', 'DNS_UPSTREAM_IP': '隧道内 DNS IPv4',
    'DNS_UPSTREAM_PORT': 'DNS TCP 端口', 'SANDBOX_TZ': '桌面时区',
    'EXPECTED_EGRESS_IP': '预期公网 IPv4（可留空）',
    'SANDBOX_UID': '桌面 UID', 'SANDBOX_GID': '桌面 GID',
}


class Failure(Exception):
    def __init__(self, code, hint):
        super().__init__(hint)
        self.code = code


def progress(args, step):
    event = {'command': args.command, 'step': step}
    print(json.dumps(event) if args.json else step, file=sys.stderr, flush=True)


def run(*args, timeout=30, stdin=None):
    try:
        return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout, stdin=stdin,
                              env={'PATH': os.environ['PATH'], 'HOME': str(Path.home())})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Failure('command_unavailable', '检查本机依赖及任务状态，确认命令未运行后再继续。') from error


def docker(*args, timeout=30, stdin=None):
    prefix = [] if os.geteuid() == 0 else ['sudo', '-n']
    return run(*prefix, 'docker', '--host=unix:///var/run/docker.sock', *args, timeout=timeout, stdin=stdin)


def compose(*args, timeout=30):
    return docker('compose', '--env-file', '.env', '-f', 'compose.yaml', *args, timeout=timeout)


def validate(values):
    defaults = read_env(ROOT / '.env.example')
    if set(values) != set(defaults) or any(values[key] != defaults[key] for key in defaults.keys() - FIELDS.keys()):
        raise Failure('template', '使用完整默认模板，保留固定镜像、协议和文件目录。')
    if not all(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_./+=-]*', value) for key, value in values.items() if key in FIELDS):
        raise Failure('format', '请检查字段字符，不接受空格、变量替换或多行内容。')
    if values['EGRESS_SERVER_PORT'].lstrip('0') == '53':
        raise Failure('port', '防火墙拒绝直连 DNS，请勿使用代理端口 53。')
    try:
        return render(ROOT, values)
    except (ValueError, KeyError, OSError) as error:
        raise Failure('configuration', '检查 IPv4、端口、时区、非 root UID/GID 和 16 字节 Base64 密钥。') from error


def configure(stream):
    target = ROOT / '.env'
    if target.exists() or target.is_symlink():
        raise Failure('exists', '已有 .env，不覆盖；请检查后直接安装。')
    values = read_env(ROOT / '.env.example')
    if os.getuid():
        values.update(SANDBOX_UID=str(os.getuid()), SANDBOX_GID=str(os.getgid()))
    if stream:
        supplied = json.load(sys.stdin)
        if not isinstance(supplied, dict) or supplied.keys() - FIELDS.keys():
            raise Failure('fields', '只接受安装指南列出的 JSON 字段。')
        values.update(supplied)
    else:
        if not sys.stdin.isatty():
            raise Failure('terminal', '请在终端输入，或使用 --stdin 传入 JSON。')
        for key, label in FIELDS.items():
            if key == 'SS_PASSWORD':
                values[key] = getpass.getpass(label + ': ')
            else:
                default = '' if key == 'EGRESS_SERVER_IP' else values[key]
                print(f'{label} [{default}]: ', end='', file=sys.stderr, flush=True)
                values[key] = input() or default
    validate(values)
    with tempfile.NamedTemporaryFile(mode='w', dir=ROOT / '.harbor') as output:
        output.writelines(f'{key}={value}\n' for key, value in values.items())
        output.flush()
        os.link(output.name, target)


def configuration(root=None):
    target = (root or ROOT) / '.env'
    if target.is_symlink() or not target.is_file() or target.stat().st_mode & 0o077:
        raise Failure('private_env', '请先运行 ./harbor init，已有 .env 须为私有普通文件（600）。')
    values = read_env(target)
    allowed = {f'{key}={value}' for key, value in values.items()}
    if any(line and not line.startswith('#') and line not in allowed for line in target.read_text().splitlines()):
        raise Failure('syntax', '请使用向导生成的无引号 KEY=value 格式。')
    return values, validate(values)


def egress_state():
    journal = ROOT / '.harbor/egress.json'
    if journal.is_symlink():
        return 'pending'
    if not journal.exists():
        return 'none'
    if journal.is_file() and not journal.stat().st_mode & 0o077:
        try:
            record = json.loads(journal.read_text())
            if isinstance(record, dict) and record.get('phase') == 'previous':
                return 'previous'
        except (OSError, ValueError):
            pass
    return 'pending'


def host_checks(native=False):
    linux = platform.system() == 'Linux'
    release = platform.freedesktop_os_release() if linux else {}
    checks = {'ubuntu_24_04_x86_64': release.get('ID') == 'ubuntu' and release.get('VERSION_ID') == '24.04' and platform.machine() == 'x86_64',
              'disk_10_gib': shutil.disk_usage(ROOT).free >= 10 * 1024**3,
              'tailscale_cli': bool(shutil.which('tailscale')),
              'curl': bool(shutil.which('curl')),
              'cpu_template': not (ROOT / 'compose.override.yaml').exists()}
    if native:
        del checks['ubuntu_24_04_x86_64']
        checks['ubuntu_24_04_arm64'] = (release.get('ID') == 'ubuntu' and release.get('VERSION_ID') == '24.04'
                                       and platform.machine() == 'aarch64' and os.geteuid() != 0)
    if checks.get('ubuntu_24_04_x86_64') or checks.get('ubuntu_24_04_arm64'):
        for name, args in [('engine', ('info', '--format', '{{.ServerVersion}}')), ('compose', ('compose', 'version'))]:
            try:
                checks[name] = docker(*args).returncode == 0
            except Failure:
                checks[name] = False
        if native:
            version = docker('version', '--format', '{{.Server.Version}} {{.Server.Arch}}')
            checks['native_engine'] = version.returncode == 0 and version.stdout.strip() == '29.5.2 arm64'
    return checks


def inventory():
    result = docker('ps', '-a', '--format', '{{.Names}}\t{{.State}}\t{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.working_dir"}}\t{{.Label "com.docker.compose.service"}}')
    if result.returncode:
        raise Failure('inventory', '无法读取本机容器，请核实 Docker 权限。')
    states = {}
    for line in result.stdout.splitlines():
        name, state, project, folder, service = line.split('\t')
        if project != 'browser-sandbox' and name not in {'sandbox-' + item for item in SERVICES}:
            continue
        if project != 'browser-sandbox' or folder != str(ROOT) or service not in SERVICES or name != 'sandbox-' + service:
            raise Failure('conflict', '发现其他部署占用同名项目或容器，拒绝操作。')
        states[service] = state
    return states


def require_stopped():
    if any(state not in ('exited', 'created') for state in inventory().values()):
        raise Failure('online', '先保存工作并执行 ./harbor stop，确认容器已全部停止。')


def browser_check(report):
    read_apps(report)
    chrome = report['chrome']
    spec = json.loads((ROOT / 'apps.lock.json').read_bytes())['chrome']
    checks = report['checks']
    checks['desktop_ready'] = report['desktop_ready'] and not report['busy']
    checks['chrome_installed'] = chrome['installed'] and chrome['version'] == spec['observed_package_version']
    checks['chrome_window'] = chrome['running']
    checks['chrome_first_run_clear'] = not chrome.get('first_run')
    if checks['chrome_installed']:
        checks.update(verify.chrome_files(ROOT, spec))
    if chrome.get('first_run'):
        raise Failure('chrome_first_run', '请用户在工作空间内自行查看并处理 Chrome 首次启动条款，再检查浏览器。')
    if not all(checks.values()):
        raise Failure('browser_not_ready', '检查 Chrome 安装、版本和策略，在工作桌面打开 Chrome 后重试。')
    report['next'] = '工作空间内已检测到 Chrome 窗口。请用户自行完成邮箱验证和授权；未检查登录结果。'


def applications(args, report, states):
    if states != dict.fromkeys(SERVICES, 'running'):
        raise Failure('offline', '请先确认三个容器运行且工作站已就绪。')
    if args.action == 'browser-check':
        diagnostic('local', report)
        browser_check(report)
        return
    runner = ('exec', '-u', 'abc', 'sandbox-webtop', '/usr/bin/python3',
              '/opt/agent-harbor/notifications/manage.py')
    if args.action != 'status':
        sources = {
            'install-chrome': ('tools/install-proot-app.py', 'apps.lock.json'),
            'install-claude': ('tools/install-proot-app.py', 'apps.lock.json', 'tools/install-secret-service.sh'),
            'setup-keyring': ('tools/install-secret-service.sh',),
            'update-claude': ('tools/update-claude.py', 'claude-update.lock.json'),
        }
        expected = {}
        for name in sources[args.action]:
            folder = 'lib' if name.startswith('tools/') else 'share'
            key = f'.local/{folder}/sandbox/{Path(name).name}'
            expected[key] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
        progress(args, args.action)
        if args.action == 'install-chrome' and args.offline:
            spec = json.loads((ROOT / 'apps.lock.json').read_bytes())['chrome']
            name = spec['layer_digest'][7:]
            try:
                layer = offline.verified(args.offline, name, name)
                if layer.stat().st_size != spec['layer_size']:
                    raise ValueError('Layer size mismatch')
            except (ValueError, OSError) as error:
                raise Failure('chrome_bundle', '请用同版下载工具补齐 Chrome 离线层，未尝试联网。') from error
            with layer.open('rb') as source:
                result = docker('exec', '-i', *runner[1:], args.action, json.dumps(expected), '--offline-stdin',
                                stdin=source, timeout=3600)
        else:
            result = docker(*runner, args.action, json.dumps(expected), timeout=3600)
        if result.returncode:
            raise Failure('application', '检查桌面就绪、操作锁、安装器摘要和应用状态。更新失败时先核对备份，不要重试覆盖。')
        report['steps'].append(args.action)
    read_apps(report)
    if args.action == 'update-claude' and report['claude']['version'] != json.loads((ROOT / 'claude-update.lock.json').read_text())['version']:
        raise Failure('app_version', '应用版本未达到锁定值，请检查更新和备份。')
    if args.action.startswith('install-') and not report[args.action.removeprefix('install-')]['installed']:
        raise Failure('app_layer', '未检测到完整应用层，请检查安装进度和日志。')
    if args.action in ('install-claude', 'setup-keyring') and not report['keyring']:
        raise Failure('keyring', '钥匙串尚未安装完整，请关闭 Claude 后检查。')


def read_apps(report):
    result = docker('exec', '-u', 'abc', 'sandbox-webtop', '/usr/bin/python3',
                    '/opt/agent-harbor/notifications/manage.py', 'status')
    if result.returncode:
        raise Failure('app_status', '无法读取桌面应用状态，请检查容器和工具版本。')
    status = json.loads(result.stdout)
    for name in ('chrome', 'claude'):
        app = status['apps'][name]
        report[name] = {key: app[key] is True for key in ('installed', 'running', 'recovery', 'present')}
        version = app.get('version')
        report[name]['version'] = version if isinstance(version, str) and re.fullmatch(r'[0-9][a-zA-Z0-9.+:~-]{0,63}', version) else None
    report['chrome']['first_run'] = status['apps']['chrome'].get('first_run') is True
    for key in ('busy', 'keyring', 'desktop_ready'):
        report[key] = status[key] is True


def seed(values, fingerprint, marker, data, proxy):
    pending = marker.parent / 'pending'
    if pending.is_symlink() or (marker.parent / 'home').exists():
        raise Failure('existing', '请核对暂存区，不接管历史数据。')
    if os.getuid() and (int(values['SANDBOX_UID']), int(values['SANDBOX_GID'])) != (os.getuid(), os.getgid()):
        raise Failure('owner', '请使用当前宿主管理员的非 root UID/GID。')
    if not pending.exists():
        if data.exists() or proxy.exists():
            raise Failure('existing', '仅支持干净安装，拒绝覆盖已有环境。')
        with tempfile.TemporaryDirectory(dir=marker.parent) as temp:
            stage = Path(temp) / 'pending'
            stage.mkdir(mode=0o700)
            home = stage / 'home'
            prepare(ROOT, data=home, target=stage / 'proxy')
            home.chmod(0o700)
            (stage / 'install').write_text(fingerprint)
            (stage / 'inode').write_text(str(home.stat().st_ino))
            stage.rename(pending)
    if any(path.is_symlink() for path in pending.iterdir()) or (pending / 'install').read_text() != fingerprint:
        raise Failure('changed', '暂存区已变化，请先核对配置与交付版本。')
    if proxy.exists():
        if not proxy.samefile(pending / 'proxy'):
            raise Failure('existing', '代理配置不是本次安装生成的文件。')
    else:
        os.link(pending / 'proxy', proxy)
    home = pending / 'home'
    if home.exists() and not data.exists():
        home.rename(data)
    if home.exists() or not data.is_dir() or str(data.stat().st_ino) != (pending / 'inode').read_text():
        raise Failure('existing', '数据目录与暂存记录不匹配，已停止安装。')
    os.link(pending / 'install', marker)
    for name in ('install', 'proxy', 'inode'):
        (pending / name).unlink()
    pending.rmdir()


def start_native(values):
    def checked(*arguments):
        result = docker(*arguments)
        if result.returncode:
            raise Failure('native_start', '无法确认容器状态。请先核对 status，不要单独重建防火墙。')
        return result.stdout

    def inspect():
        containers = json.loads(checked('inspect', *['sandbox-' + name for name in SERVICES]))
        checks = verify.container_checks(ROOT, values, containers)
        for key in ('all_containers_running', 'firewall_healthy'):
            checks.pop(key)
        if not containers[0]['State']['Running']:
            checks.pop('loopback_publish_only')
        bindings = containers[0]['HostConfig'].get('PortBindings')
        if (not all(checks.values()) or not verify.native_restart_disabled(containers)
                or bindings != {'3001/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '3001'}]}
                or not verify.native_files(ROOT, containers[2])
                or any(item['State']['Status'] not in ('created', 'exited', 'running') for item in containers)):
            raise Failure('native_policy', '启动策略、工作空间或网络配置不匹配。请核对原版部署，不会改写现有容器。')
        return containers

    containers = inspect()
    firewall, proxy, desktop = containers
    identities = [item['Id'] for item in containers]
    if not firewall['State']['Running']:
        if proxy['State']['Running'] or desktop['State']['Running']:
            raise Failure('native_start', '防火墙已停止但仍有依赖服务运行，请先保存工作并停止整组服务。')
        checked('start', firewall['Id'])
    deadline = time.monotonic() + 45
    for index in (1, 2):
        while True:
            current = inspect()
            if ([item['Id'] for item in current] != identities
                    or not all(item['State']['Running'] for item in current[:index])):
                raise Failure('native_start', '启动期间容器状态变化，已停止后续启动。')
            health = current[0]['State'].get('Health', {}).get('Status')
            if health == 'healthy':
                break
            if health != 'starting' or time.monotonic() >= deadline:
                raise Failure('native_firewall', '防火墙未就绪，不启动后续服务。')
            time.sleep(1)
        ipv4 = checked('exec', firewall['Id'], 'iptables', '-S', 'OUTPUT')
        ipv6 = checked('exec', firewall['Id'], 'ip6tables', '-S', 'OUTPUT')
        if not verify.firewall_matches(ROOT, values, ipv4, ipv6):
            raise Failure('native_firewall', '防火墙规则与当前配置不符，不启动后续服务。')
        if not current[index]['State']['Running']:
            checked('start', identities[index])


def deploy(args, report):
    command = args.command
    values, expected = configuration()
    data = ROOT / 'webtop-data'
    proxy = ROOT / 'config/sing-box.json'
    marker = ROOT / '.harbor/install'
    fingerprint = snapshot.fingerprint(ROOT)
    states = inventory()
    native = getattr(args, 'experimental_arm64', False)
    if native:
        active = docker('ps', '-a', '--format', '{{.Names}}')
        if active.returncode:
            raise Failure('inventory', '无法确认原生应用是否仍在运行。')
        sessions = sorted(set(active.stdout.splitlines()) & {'harbor-native-chrome', 'harbor-native-claude'})
        report['native_sessions'] = sessions
        if sessions and command not in ('status', 'resources'):
            raise Failure('native_busy', '请保存工作并退出原生应用后再操作底座。')
    if command == 'status':
        report['services'] = {name: states.get(name, 'absent') for name in SERVICES}
        report['rollback_pending'] = rollback.pending(ROOT).exists()
        if native:
            report['egress_change'] = egress_state()
            report['last_failures'] = launch_result.read(ROOT / '.harbor')
            from native_session import session_status
            report['native_apps'] = {
                app: session_status(app) if 'harbor-native-' + app in sessions else {'state': 'absent', 'passed': False}
                for app in ('chrome', 'claude')
            }
        return
    if data.is_symlink() or proxy.is_symlink() or marker.is_symlink():
        raise Failure('symlink', '拒绝通过符号链接部署。')
    if command == 'stop':
        if not marker.is_file():
            raise Failure('unmanaged', '拒绝停止未经向导管理的工作站。')
        if states and compose('stop', timeout=120).returncode:
            raise Failure('stop', '停止失败，请检查容器状态。')
        require_stopped()
        return
    if marker.exists() and marker.read_text() != fingerprint:
        raise Failure('changed', '配置或交付文件已变化，请先核对备份和升级流程。')
    if command == 'app' and args.action == 'abort-rollback':
        if not marker.is_file():
            raise Failure('unmanaged', '只能撤销当前受管理工作站的回滚。')
        rollback.abort(ROOT, require_stopped)
        report['steps'].append('abort-rollback')
        return
    if rollback.pending(ROOT).exists() or rollback.pending(ROOT).is_symlink():
        raise Failure('rollback_pending', '切换未结束，保持停机并核对后执行 ./harbor app abort-rollback。')
    if command == 'install' and not marker.exists():
        if states or (ROOT / 'native-data').exists() or (ROOT / 'native-data').is_symlink():
            raise Failure('existing', '仅支持干净安装，拒绝覆盖已有环境。')
        progress(args, 'prepare')
        seed(values, fingerprint, marker, data, proxy)
        report['steps'].append('prepared')
    if not marker.exists():
        raise Failure('unmanaged', '只能启动由本向导安装的工作站。')
    if not (data / '.local/bin').is_dir() or not proxy.is_file() or proxy.stat().st_mode & 0o077 or proxy.read_text() != expected:
        raise Failure('drift', '数据目录或代理配置缺失、不一致或权限过宽，请从备份核对，勿覆盖。')
    if command == 'acceptance':
        if states != dict.fromkeys(SERVICES, 'running'):
            raise Failure('offline', '未观察到所有服务运行，请记录实际状态，不要自动启动。')
        acceptance.collect(ROOT, args, report, fingerprint, diagnostic, read_apps)
        return
    if command == 'resources':
        try:
            report['resources'] = resources.sample(docker, inventory, SERVICES, args.samples, ROOT if native else None)
            if native:
                report['native_sessions'] = ['harbor-native-' + app for app in ('chrome', 'claude')
                                             if app in report['resources']['summary']]
        except (OSError, ValueError, KeyError) as error:
            raise Failure('resources', '无法取得完整样本，请核对底座、应用会话是否稳定及 Docker 统计权限。') from error
        return
    if command == 'open':
        if states != dict.fromkeys(SERVICES, 'running'):
            raise Failure('offline', '工作站未运行，请先核对状态。')
        diagnostic('local', report)
        result = run('tailscale', 'serve', 'status', '--json')
        if result.returncode:
            raise Failure('serve', '请核对本机 Tailscale Serve 状态及读取权限。')
        checks, url = private_route(json.loads(result.stdout))
        report['checks'].update(checks)
        if not url:
            raise Failure('serve', '未找到唯一的私有 HTTPS 入口，请核对 Serve 路由和 Funnel 状态。')
        report['url'] = url
        return
    if command == 'uninstall':
        if not args.confirm:
            raise Failure('confirmation', '请先备份并停止工作站；确认仅移除本组容器后加 --confirm。')
        require_stopped()
        if states:
            progress(args, 'remove_containers')
            if compose('rm', '-f', *[name for name in SERVICES if name in states], timeout=120).returncode or inventory():
                raise Failure('uninstall', '未确认所有容器已移除，请检查 status；不会删除工作目录。')
            report['steps'].append('remove_containers')
        report['next'] = '工作站容器已移除。保留数据、配置、镜像、网络及访问设置，请单独核对私有入口。'
        return
    if command == 'backup':
        progress(args, 'snapshot')
        report['snapshot'] = snapshot.backup(ROOT, args.target, require_stopped)
        report['next'] = '已核验私有副本。保持私密，在独立目录演练 restore。'
        return
    if command in ('app', 'update'):
        if args.action == 'rollback-claude':
            progress(args, args.action)
            report['rollback'] = rollback.apply(ROOT, args.source, require_stopped)
            report['steps'].append(args.action)
            report['next'] = '应用层已切换，仍处于停机状态。启动后核对版本、登录和文件。'
            return
        applications(args, report, states)
        return
    if command != 'install' and set(states) != set(SERVICES):
        raise Failure('incomplete', '容器不完整，请核对状态后继续 install。')
    progress(args, 'config')
    if compose('config', '--quiet').returncode:
        raise Failure('config', '请核对 Compose 配置。')
    report['steps'].append('config')
    steps = []
    if command == 'install' and args.offline and set(states) != set(SERVICES):
        def offline_step(name):
            progress(args, name)
            report['offline_stage'] = name

        try:
            offline.install(ROOT, args.offline, values, docker, compose, offline_step, 'arm64' if native else 'amd64')
        except (OSError, ValueError, KeyError) as error:
            raise Failure('offline_install', '检查离线目录完整性、Docker 镜像存储及当前阶段；不会回退联网拉取。') from error
        report['steps'].append('offline_install')
    elif command == 'install' and set(states) != set(SERVICES):
        steps.extend([('pull', ['pull', 'singbox', 'webtop']), ('build', ['build', 'firewall']),
                      ('up', ['up', '-d', '--no-recreate'])])
    elif any(state != 'running' for state in states.values()):
        if native:
            progress(args, 'start')
            start_native(values)
            report['steps'].append('start')
        else:
            steps.append(('start', ['start']))
    for name, arguments in steps:
        progress(args, name)
        if compose(*arguments, timeout=1800).returncode:
            raise Failure(name, '检查 Docker、磁盘和镜像访问，核对 status 后重试原命令。')
        report['steps'].append(name)
    report['services'] = inventory()
    if report['services'] != dict.fromkeys(SERVICES, 'running'):
        raise Failure('startup', '容器未全部运行，请检查本机 Compose 日志。')
    report['next'] = '底座运行中。先执行 ./harbor doctor --local；登录前在工作空间安装并打开 Chrome，再运行 ./harbor app browser-check。'
    if native:
        report['next'] = '实验底座运行中，应用尚未验收。请先执行 ./harbor doctor --experimental-arm64 --local。'


def diagnostic(mode, report):
    checks = report['checks']
    report['mode'] = mode
    flags = [] if mode == 'runtime' else ['--' + mode]
    result = run(sys.executable, 'tools/verify.py', '--json', *flags, timeout=180)
    summary = json.loads(result.stdout) if result.stdout else {}
    checks.update(summary.get('results', {}))
    if mode == 'egress':
        for key in ('proxy_returns_public_ipv4', 'direct_public_blocked', 'direct_drop_observed'):
            checks[key] = checks.get(key) is True
    checks[mode] = result.returncode == 0 and summary.get('mode') == mode and summary.get('passed') is True and all(checks.values())
    if not checks[mode]:
        raise Failure(mode, '请检查失败项、容器就绪和网络隔离。完整验收还需 Serve；本地检查不做公网探测。')


def execute(args, report):
    checks = report['checks']
    checks['integrity'] = run(sys.executable, 'tools/verify.py', '--static').returncode == 0
    if not checks['integrity']:
        raise Failure('integrity', '交付文件校验失败，请核对可信来源，不要直接刷新摘要。')
    if args.command == 'control':
        if os.geteuid() == 0:
            raise Failure('operator', '请以普通宿主管理员启动，不要使用 root。')
        control.serve(ROOT, args.allow)
        return
    if args.command == 'capabilities':
        report.update(schema=1, commands=COMMANDS, app_actions=APP_ACTIONS,
                      install={'host': 'ubuntu-24.04-x86_64', 'profile': 'cpu', 'protocol': '2022-blake3-aes-128-gcm',
                               'fields': list(FIELDS), 'required': ['EGRESS_SERVER_IP', 'SS_PASSWORD'], 'input': 'stdin-json',
                               'offline': '--offline DIRECTORY', 'required_apps': ['chrome'],
                               'browser_check': 'app browser-check', 'chrome_offline': 'app install-chrome --offline DIRECTORY'},
                      doctor={'--static': 'files', '--local': 'local-only', '--egress': 'public-probes-without-serve',
                              '--runtime': 'public-probes-and-serve'},
                      versions={'claude_update': json.loads((ROOT / 'claude-update.lock.json').read_text())['version']})
        return
    if args.command == 'init':
        configure(args.stdin)
        return
    if args.command == 'restore':
        progress(args, 'restore')
        loader = private_check.load if args.archive else None
        report['snapshot'] = snapshot.restore(ROOT, args.source, args.target, configuration, loader)
        report['next'] = '已恢复到独立目录，未启动服务。核对权限、文件和主机后再执行 install。'
        return
    if args.command == 'doctor' and args.static:
        return
    if args.command not in ('status', 'stop') and egress_state() == 'pending':
        raise Failure('egress_pending', '出口切换尚未完成。请先恢复上次出口，不要重新安装。')
    if getattr(args, 'experimental_arm64', False):
        if args.command == 'install' and not args.offline:
            raise Failure('native_offline', 'ARM64 实验安装必须提供 --offline 目录，不回退到联网安装。')
        if args.command == 'doctor' and args.runtime:
            raise Failure('native_local', 'ARM64 请用 --local 做本地诊断，或 --egress 单独验证公网出口。')
        checks.update(host_checks(native=True))
    else:
        checks.update(host_checks())
    needs_serve = args.command == 'open' or (args.command in ('doctor', 'acceptance') and args.runtime)
    if not needs_serve:
        checks.pop('tailscale_cli', None)
    if args.command in ('status', 'resources', 'stop', 'backup', 'uninstall') or (args.command == 'app' and args.action in ('rollback-claude', 'abort-rollback')):
        for key in ('disk_10_gib', 'curl', 'cpu_template'):
            checks.pop(key, None)
    if args.command == 'doctor':
        mode = 'local' if args.local else 'egress' if args.egress else 'runtime' if args.runtime else None
        if (ROOT / '.env').exists():
            configuration()
            checks['configuration'] = True
        elif all(checks.values()) and not mode:
            report['next'] = ('仅独立测试客机：./harbor install --experimental-arm64 --offline DIRECTORY'
                              if args.experimental_arm64 else '首次安装请执行 ./harbor install。')
        if mode and all(checks.values()):
            if not checks.get('configuration') or set(inventory()) != set(SERVICES):
                raise Failure('missing', '请先完成部署。')
            diagnostic(mode, report)
    if not all(checks.values()):
        raise Failure('preflight', '检查 Ubuntu 版本、可用空间、依赖、CPU 模板和 sudo -v 授权；运行项见故障指南。')
    if args.command == 'install' and not (ROOT / '.env').exists():
        configure(args.stdin)
    elif args.command == 'install' and args.stdin:
        raise Failure('exists', '已有配置，继续安装请去掉 --stdin。')
    if args.command != 'doctor':
        deploy(args, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    for name, description in COMMANDS.items():
        command = commands.add_parser(name, help=description, description=description, allow_abbrev=False)
        command.add_argument('--json', action='store_true')
        if name in ('install', 'doctor', 'status', 'resources', 'start', 'stop', 'backup', 'uninstall'):
            command.add_argument('--experimental-arm64', action='store_true', help='仅 Ubuntu ARM64 独立测试客机，不代表正式支持')
        if name == 'acceptance':
            command.add_argument('phase', choices=['before-reboot', 'after-reboot'])
            command.add_argument('run_id', help='本次验收编号，两次使用相同值，例如 test-01')
            command.add_argument('--runtime', action='store_true', help='额外检查 Serve 并发起公网探测，需单独授权')
        if name == 'control':
            command.add_argument('--allow', action='append', choices=sorted(control.OPT_IN), default=[])
        if name == 'uninstall':
            command.add_argument('--confirm', action='store_true', help='remove only stopped Harbor containers; keep private data')
        if name == 'update':
            command.add_argument('component', choices=['claude'], help='apply the pinned Claude Desktop package only')
        if name == 'app':
            command.add_argument('action', choices=APP_ACTIONS)
            command.add_argument('source', nargs='?', type=Path, help='仅 rollback-claude：更新前的离线备份绝对路径')
        if name == 'restore':
            command.add_argument('--archive', action='store_true', help='从本人可信的原名私有 .tar 直接恢复，不覆盖已有目录')
            command.add_argument('source', type=Path)
        if name in ('backup', 'restore'):
            command.add_argument('target', type=Path)
        if name in ('init', 'install'):
            command.add_argument('--stdin', action='store_true', help='read configuration JSON from stdin')
        if name == 'resources':
            command.add_argument('--samples', type=int, default=3, metavar='1..30')
        if name in ('install', 'app'):
            command.add_argument('--offline', type=Path, metavar='DIRECTORY', help='从已校验的本地目录安装底座或 Chrome，不回退到联网下载')
        if name == 'doctor':
            mode = command.add_mutually_exclusive_group()
            mode.add_argument('--static', action='store_true', help='only verify repository checksums')
            mode.add_argument('--local', action='store_true', help='check local containers and loopback without public probes or Serve')
            mode.add_argument('--egress', action='store_true', help='check local isolation, proxy IPv4 and blocked direct TCP without Serve')
            mode.add_argument('--runtime', action='store_true', help='include network probes and Serve checks')
    args = parser.parse_args()
    if args.command == 'resources' and not 1 <= args.samples <= 30:
        parser.error('Sample count must be between 1 and 30')
    if args.command == 'app' and args.offline and args.action != 'install-chrome':
        parser.error('Only install-chrome supports offline application installation')
    if args.command == 'acceptance' and not re.fullmatch('[a-z0-9][a-z0-9-]{0,31}', args.run_id):
        parser.error('Use a short lowercase alphanumeric run ID with optional hyphens')
    if args.command == 'app' and (args.action == 'rollback-claude') != (args.source is not None):
        parser.error('Only rollback-claude requires a snapshot directory')
    report = {'command': args.command, 'checks': {}, 'steps': [], 'ok': False}
    if args.command == 'update':
        args.action = 'update-claude'
        report['component'] = args.component
    try:
        os.umask(0o077)
        with (ROOT / 'checksums.sha256').open() as lock:
            if probe_host.is_wsl() and args.command not in ('capabilities', 'status', 'stop') and not (
                    args.command == 'doctor' and args.static):
                raise Failure('wsl_unverified', 'WSL 尚未通过运行验收。请使用 Windows 实验预检，不要直接部署。')
            if args.command not in ('doctor', 'status', 'resources', 'open', 'capabilities', 'control'):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                (ROOT / '.harbor').mkdir(mode=0o700, exist_ok=True)
            if (ROOT / '.harbor').is_symlink():
                raise Failure('symlink', '拒绝使用链接状态目录。')
            execute(args, report)
        report['ok'] = True
    except Failure as error:
        report.update(error=error.code, hint=str(error))
    except snapshot.SnapshotError as error:
        report.update(error='snapshot', hint=str(error))
    except acceptance.EvidenceError as error:
        report.update(error='acceptance', hint=str(error))
    except BlockingIOError:
        report.update(error='busy', hint='其他管理操作正在进行，请稍后查看状态。')
    except (OSError, ValueError, KeyError, TypeError, EOFError, KeyboardInterrupt):
        report.update(error='input_or_io', hint='请核对输入格式、权限和磁盘，确认当前进度后继续。')
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        for name, description in report.get('commands', {}).items():
            print(f'{name:14} {description}')
        for key, value in report['checks'].items():
            print('PASS' if value else 'FAIL', key)
        for service, state in report.get('services', {}).items():
            print(service, state)
        for app, evidence in report.get('native_apps', {}).items():
            descriptions = {'absent': '未启动', 'ready': '窗口与渲染隔离检查通过',
                            'awaiting_consent': '请在桌面查看首次启动条款', 'unverified': '尚未通过检查'}
            print(app, descriptions[evidence['state']])
            if evidence['state'] == 'absent' and app in report.get('last_failures', {}):
                print(app, '最近一次面板启动失败类别：', report['last_failures'][app])
        if 'snapshot' in report:
            print(report['snapshot'])
        for service, metrics in report.get('resources', {}).get('summary', {}).items():
            print(service, '中位数 / 峰值', ' '.join(f"{key}: {value['median']} / {value['peak']}" for key, value in metrics.items()))
        if report.get('rollback_pending'):
            print('回滚未完成，请保持停机并核对。')
        if 'rollback' in report:
            print(report['rollback'])
        if 'url' in report:
            print(report['url'])
        if args.command in ('app', 'update') and 'desktop_ready' in report:
            for name in ('chrome', 'claude', 'desktop_ready', 'busy', 'keyring'):
                print(name, report[name])
        print(report.get('hint') or report.get('next') or 'OK')
    return 0 if report['ok'] else 1
