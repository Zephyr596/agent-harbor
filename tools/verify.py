#!/usr/bin/env python3
"""Read-only artifact and runtime checks; never stops services or prints secrets."""
import argparse
import hashlib
import ipaddress
import json
import os
import platform
import re
from pathlib import Path
import subprocess
import sys

from prepare import egress_mode, read_env, render
import offline

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ('firewall', 'singbox', 'webtop')


def chrome_files(root, spec, *, workspace=None):
    layer = (workspace or root) / 'webtop-data/proot-apps/ghcr.io_linuxserver_proot-apps_chrome'
    policy = layer / 'etc/opt/chrome/policies/managed/sandbox-proxy.json'
    marker = layer / 'SHALAYER'
    return {
        'chrome_policy': policy.resolve() == policy and policy.is_file()
                         and policy.read_bytes() == (root / 'policies/chrome-managed.json').read_bytes(),
        'chrome_layer': marker.resolve() == marker and marker.is_file()
                        and marker.read_text().strip() == spec['layer_digest'],
    }


def integrity(root):
    checks = {}
    for line in (root / 'checksums.sha256').read_text().splitlines():
        expected, name = line.split('  ', 1)
        path = root / name
        checks['file:' + name] = (path.is_relative_to(root) and path.resolve() == path and path.is_file()
                                  and hashlib.sha256(path.read_bytes()).hexdigest() == expected)
    checks['manifest_present'] = bool(checks)
    return checks


def firewall_matches(root, env, ipv4, ipv6):
    inputs = {'IPV4_RULES': ipv4.rstrip('\n'), 'IPV6_RULES': ipv6.rstrip('\n'),
              'EGRESS_MODE': env.get('EGRESS_MODE', 'shadowsocks'),
              'EGRESS_SERVER_IP': env['EGRESS_SERVER_IP'], 'EGRESS_SERVER_PORT': env['EGRESS_SERVER_PORT'],
              'DNS_UPSTREAM_IP': env.get('DNS_UPSTREAM_IP', ''), 'DNS_UPSTREAM_PORT': env.get('DNS_UPSTREAM_PORT', '53')}
    result = subprocess.run(['sh', str(root / 'firewall/check.sh'), '--snapshot'],
                            env=inputs, capture_output=True, timeout=5)
    return result.returncode == 0


def pinned_image(service, container, env):
    key = offline.IMAGES[service][0]
    reference = container['Config']['Image']
    if reference == env[key]:
        return True
    architecture = 'arm64' if platform.system() == 'Linux' and platform.machine() == 'aarch64' else 'amd64'
    return bool(re.fullmatch(f'agent-harbor/{service}:[0-9a-f]{{32}}', reference)
                and offline.matches(service, container.get('Image'), architecture))


def container_checks(root, env, containers, *, workspace=None):
    firewall, proxy, desktop = containers
    hosts = [container['HostConfig'] for container in containers]
    labels = [container['Config'].get('Labels') or {} for container in containers]
    ports = firewall['NetworkSettings']['Ports'] or {}
    bindings = {port: targets for port, targets in ports.items() if targets}
    options = hosts[2].get('SecurityOpt') or []
    dropped = {cap.removeprefix('CAP_') for cap in hosts[2].get('CapDrop') or []}
    added = [{cap.removeprefix('CAP_') for cap in host.get('CapAdd') or []} for host in hosts]
    mounts = [mount for container in containers for mount in container['Mounts']]
    config = root / 'config/sing-box.json'
    return {
        'deployment_identity': all(
            label.get('com.docker.compose.project') == 'browser-sandbox'
            and label.get('com.docker.compose.service') == service
            and label.get('com.docker.compose.project.working_dir') == str(root)
            for label, service in zip(labels, SERVICES)),
        'all_containers_running': all(container['State']['Running'] and not container['State'].get('Paused')
                                      for container in containers),
        'firewall_healthy': firewall['State'].get('Health', {}).get('Status') == 'healthy',
        'webtop_image_pinned': pinned_image('webtop', desktop, env),
        'singbox_image_pinned': pinned_image('singbox', proxy, env),
        'loopback_publish_only': bindings == {'3001/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '3001'}]},
        'shared_firewall_netns': hosts[0]['NetworkMode'] != 'host' and all(
            host['NetworkMode'] == 'container:' + firewall['Id'] for host in hosts[1:]),
        'not_privileged': all(not host['Privileged'] for host in hosts),
        'restricted_caps': added == [{'NET_ADMIN'}, set(), set()] and 'ALL' in (hosts[0].get('CapDrop') or []),
        'desktop_network_caps_dropped': {'NET_ADMIN', 'NET_RAW'} <= dropped,
        'desktop_sudo_disabled': 'DISABLE_SUDO=true' in desktop['Config']['Env'],
        'no_new_privileges': any(item in ('no-new-privileges:true', 'no-new-privileges=true') for item in options),
        'security_profiles': not any('unconfined' in option for host in hosts for option in (host.get('SecurityOpt') or [])),
        'no_docker_socket_mount': not any(mount[key].endswith('docker.sock') for mount in mounts
                                          for key in ('Source', 'Destination')),
        'private_proxy_mount': len(proxy['Mounts']) == 1 and proxy['Mounts'][0]['Source'] == str(config)
                               and proxy['Mounts'][0]['Destination'] == '/etc/sing-box/config.json'
                               and not proxy['Mounts'][0]['RW'],
        'persistent_home': any(mount['Source'] == str((workspace or root) / 'webtop-data') and mount['Destination'] == '/config'
                               and mount['RW'] for mount in desktop['Mounts']),
    }


def output_drops(docker):
    output = docker('exec', 'sandbox-firewall', 'iptables', '-nvxL', 'OUTPUT')
    match = re.match(r'^Chain OUTPUT \(policy DROP (\d+) packets,', output)
    if not match:
        raise ValueError('Unconfirmed OUTPUT policy')
    return int(match[1])


def egress_required(env):
    """Network checks that must pass for this egress mode."""
    required = ['proxy_returns_public_ipv4']
    if egress_mode(env) == 'shadowsocks':
        required += ['direct_public_blocked', 'direct_drop_observed']
    else:
        required.append('private_networks_rejected')
    if env.get('EXPECTED_EGRESS_IP'):
        required.append('expected_public_egress')
    return required


PRIVATE_PROBE = '''import socket
with socket.socket() as sock:
    sock.settimeout(3)
    try:
        sock.connect(("10.255.255.1", 443))
    except ConnectionRefusedError:
        print("rejected")
    except OSError:
        print("other")
    else:
        print("reachable")'''


def network_checks(checks, env, docker):
    if not all(checks.values()):
        checks['network_probes_allowed'] = False
        return
    try:
        egress = docker('exec', '-u', 'abc', 'sandbox-webtop', 'curl', '-q', '-fsS', '--max-time', '20',
                        '--noproxy', '', '-x', 'http://127.0.0.1:2080', 'https://api.ipify.org', timeout=25).strip()
        address = ipaddress.IPv4Address(egress)
        checks['proxy_returns_public_ipv4'] = address.is_global and not address.is_multicast
        if env.get('EXPECTED_EGRESS_IP'):
            checks['expected_public_egress'] = egress == env['EXPECTED_EGRESS_IP']
    except (RuntimeError, ValueError, subprocess.TimeoutExpired):
        checks['proxy_returns_public_ipv4'] = False
    if egress_mode(env) == 'direct':
        # Direct mode reaches the public internet, but the host's private networks stay rejected.
        checks['private_networks_rejected'] = False
        try:
            outcome = docker('exec', '-u', 'abc', 'sandbox-webtop', '/usr/bin/python3', '-I', '-B', '-c', PRIVATE_PROBE)
            checks['private_networks_rejected'] = outcome.strip() == 'rejected'
        except (RuntimeError, subprocess.TimeoutExpired):
            pass
        return
    checks['direct_public_blocked'] = False
    checks['direct_drop_observed'] = False
    if env.get('EGRESS_SERVER_IP') == '1.1.1.1' and int(env['EGRESS_SERVER_PORT']) == 443:
        return
    probe = '''import socket
with socket.socket() as sock:
    sock.settimeout(3)
    try:
        sock.connect(("1.1.1.1", 443))
    except TimeoutError:
        print("timeout")
    else:
        print("reachable")'''
    try:
        before = output_drops(docker)
        outcome = docker('exec', '-u', 'abc', 'sandbox-webtop', '/usr/bin/python3', '-I', '-B', '-c', probe)
        checks['direct_drop_observed'] = output_drops(docker) > before
        checks['direct_public_blocked'] = outcome.strip() == 'timeout' and checks['direct_drop_observed']
    except (RuntimeError, ValueError, subprocess.TimeoutExpired):
        return


def private_route(serve):
    hosts = []
    for endpoint, route in serve.get('Web', {}).items():
        host, _, port = endpoint.rpartition(':')
        if port != '443' or len(host) > 253 or not host.endswith('.ts.net'):
            continue
        if not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.')):
            continue
        if route.get('Handlers', {}).get('/', {}).get('Proxy') == 'https+insecure://127.0.0.1:3001':
            hosts.append(host)
    checks = {
        'tailscale_https': serve.get('TCP', {}).get('443', {}).get('HTTPS') is True,
        'tailscale_loopback_backend': len(hosts) == 1,
        'funnel_not_enabled': not any((serve.get('AllowFunnel') or {}).values()),
    }
    return checks, ('https://' + hosts[0] + '/' if all(checks.values()) else None)


def serve_checks():
    result = subprocess.run(['tailscale', 'serve', 'status', '--json'], capture_output=True, text=True, timeout=10)
    if result.returncode:
        return {'tailscale_status_available': False}
    return private_route(json.loads(result.stdout))[0]


def project_access(container, expected):
    mounted = {mount['Destination']: mount for mount in container['Mounts']}
    return all(mounted.get(target, {}).get('Source') == str(source)
               and mounted[target].get('Type') == 'bind' and mounted[target].get('RW') is True
               for target, source in expected.items())


def native_files(root, desktop):
    try:
        return ('FILE_MANAGER_PATH=/config/projects' in desktop['Config']['Env']
                and project_access(desktop, offline.project_mounts(root)))
    except (OSError, ValueError):
        return False


def native_restart_disabled(containers):
    return len(containers) == len(SERVICES) and all(
        container['HostConfig'].get('RestartPolicy', {}).get('Name') == 'no' for container in containers)


def runtime(root, checks, public, *, egress_only=False, local_engine=False, workspace=None):
    env = read_env(root / '.env')
    if local_engine:
        prefix = ['/usr/bin/docker', '--host=unix:///run/docker.sock']
    else:
        prefix = [] if os.geteuid() == 0 else ['sudo', '-n']
        prefix.extend(['docker', '--host=unix:///var/run/docker.sock'])

    def docker(*args, timeout=20):
        result = subprocess.run(prefix + list(args), capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError('Docker diagnostic failed')
        return result.stdout

    containers = [json.loads(docker('inspect', 'sandbox-' + service))[0] for service in SERVICES]
    checks.update(container_checks(root, env, containers, workspace=workspace))
    if platform.system() == 'Linux' and platform.machine() == 'aarch64':
        checks['workspace_files'] = native_files(workspace or root, containers[2])
        checks['explicit_start_only'] = native_restart_disabled(containers)
    if not checks['deployment_identity'] or not checks['all_containers_running']:
        checks['runtime_stopped'] = False
        return
    ipv4 = docker('exec', 'sandbox-firewall', 'iptables', '-S', 'OUTPUT')
    ipv6 = docker('exec', 'sandbox-firewall', 'ip6tables', '-S', 'OUTPUT')
    checks['ordered_egress_rules'] = firewall_matches(root, env, ipv4, ipv6)
    firewall_ns = docker('exec', 'sandbox-firewall', 'readlink', '/proc/self/ns/net').strip()
    desktop_ns = docker('exec', '-u', 'abc', 'sandbox-webtop', 'readlink', '/proc/self/ns/net').strip()
    checks['live_desktop_netns'] = bool(firewall_ns) and firewall_ns == desktop_ns
    checks['configured_timezone'] = docker('exec', 'sandbox-webtop', 'printenv', 'TZ').strip() == env['SANDBOX_TZ']
    status = docker('exec', '-u', 'abc', 'sandbox-webtop', 'cat', '/proc/self/status')
    checks['desktop_nnp_1'] = 'NoNewPrivs:\t1' in status.splitlines()
    desktop = prefix + ['exec', '-u', 'abc', 'sandbox-webtop']
    sudo = subprocess.run(desktop + ['sudo', '-n', 'true'], capture_output=True, timeout=8)
    checks['desktop_sudo_denied'] = sudo.returncode in (1, 127)
    config = root / 'config/sing-box.json'
    checks['private_configuration'] = all(path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077
                                          for path in (root / '.env', config))
    checks['dns_no_fallback'] = checks['private_configuration'] and json.loads(config.read_text()) == json.loads(render(root, env))
    for name, command in {
        'ready_proot': ['/config/.local/bin/proot', '/bin/true'],
        'ready_proot-apps': ['test', '-x', '/config/.local/bin/proot-apps'],
        'app_cache_writable': ['test', '-w', '/config/.cache'],
    }.items():
        result = subprocess.run(desktop + command, capture_output=True, timeout=10)
        checks[name] = result.returncode == 0
    if checks['loopback_publish_only']:
        response = subprocess.run(['curl', '-q', '--noproxy', '*', '-ksS', '--max-time', '8', '-o', '/dev/null',
                                   '-w', '%{http_code}', 'https://127.0.0.1:3001/'], capture_output=True, text=True, timeout=10)
        checks['desktop_https'] = response.returncode == 0 and response.stdout == '200'
    if public:
        checks.update(serve_checks())
    if public or egress_only:
        network_checks(checks, env, docker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--static', action='store_true')
    mode.add_argument('--local', action='store_true')
    mode.add_argument('--egress', action='store_true')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    checks = integrity(ROOT)
    if not args.static and all(checks.values()):
        try:
            runtime(ROOT, checks, not (args.local or args.egress), egress_only=args.egress)
        except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired):
            checks['diagnostic_completed'] = False
    passed = all(checks.values())
    selected = 'static' if args.static else 'local' if args.local else 'egress' if args.egress else 'runtime'
    summary = {'passed': passed, 'checks': len(checks), 'mode': selected}
    if args.json:
        summary['results'] = {key: value for key, value in checks.items() if not key.startswith('file:')}
        summary['results']['integrity'] = all(value for key, value in checks.items() if key.startswith('file:'))
    else:
        for name, passed_check in checks.items():
            print('PASS' if passed_check else 'FAIL', name)
    print(json.dumps(summary))
    return 0 if passed else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('Verification stopped:', type(error).__name__, file=sys.stderr)
        sys.exit(2)
