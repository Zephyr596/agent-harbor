"""Exercise the shipped proxy and firewall on a disposable, internal-only Docker network."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import platform
import re
import secrets
import tempfile
import time

import offline
import verify
from prepare import read_env, render

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = (ROOT / 'tools/egress_fixture.py').read_text()
PROXY = '192.0.2.10'
ORIGIN = '192.0.2.12'


def require(condition, stage):
    if not condition:
        raise ValueError(stage)


def docker(*args):
    import harbor
    result = harbor.docker(*args)
    require(result.returncode == 0, 'Docker operation failed: ' + args[0])
    return result.stdout.strip()


def configurations(folder, values):
    server = json.loads((ROOT / 'server/sing-box.shadowsocks.example.json').read_text())
    inbound, = server['inbounds']
    inbound['password'] = values['SS_PASSWORD']
    require(inbound['method'] == values['SS_METHOD'] and inbound['listen_port'] == int(values['EGRESS_SERVER_PORT']),
            'Client and server templates do not match')
    (folder / 'server.json').write_text(json.dumps(server))
    (folder / 'client.json').write_text(render(ROOT, values))


def counters(text):
    policy = re.search(r'^Chain OUTPUT \(policy DROP (\d+) packets', text)
    require(policy, 'No default drop counter')
    blocked = {'drop': int(policy[1])}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) > 4 and fields[2] == 'REJECT' and 'dpt:53' in fields:
            require(fields[3] in ('tcp', 'udp') and fields[3] not in blocked, 'Unexpected DNS rule')
            blocked[fields[3]] = int(fields[0])
        if len(fields) > 4 and fields[2] == 'REJECT' and '127.0.0.11' in fields:
            require('embedded' not in blocked, 'Duplicate embedded DNS rule')
            blocked['embedded'] = int(fields[0])
    require(len(blocked) == 4, 'Missing DNS counter')
    return blocked


def wait_listener(observer, service, address, port, run):
    probe = '''import socket, sys, time
deadline = time.monotonic() + 12
while True:
    with socket.socket() as client:
        client.settimeout(0.5)
        if client.connect_ex((sys.argv[1], int(sys.argv[2]))) == 0:
            break
    if time.monotonic() >= deadline:
        sys.exit(1)
    time.sleep(0.2)'''
    result = run('exec', observer, '/usr/bin/python3', '-I', '-B', '-c', probe, address, str(port))
    require(result.returncode == 0, f'{service} listener not ready')


def run_trial(tags, folder, values, cleanup, run, progress):
    def docker(*args):
        result = run(*args)
        require(result.returncode == 0, 'Docker operation failed: ' + args[0])
        return result.stdout.strip()

    network = docker('network', 'create', '--internal', '--subnet=192.0.2.0/24', 'harbor-lab-' + secrets.token_hex(8))
    cleanup.callback(docker, 'network', 'rm', network)
    require(docker('network', 'inspect', '--format', '{{.Internal}}', network) == 'true', 'External network')
    user = f'{os.getuid()}:{os.getgid()}'

    def launch(target, *args, firewall=False):
        options = ['--cap-add=NET_ADMIN', '--tmpfs=/run:rw,noexec,nosuid,nodev'] if firewall else ['--user', user]
        network_args = ['--network', network, '--ip', target] if target.startswith('192.0.2.') else ['--network', target]
        container = docker('create', '--pull=never', '--cap-drop=ALL', '--read-only',
                           '--security-opt=no-new-privileges:true', *network_args, *options, *args)
        cleanup.callback(docker, 'rm', '-fv', container)
        docker('start', container)
        return container

    def fixture(address, role):
        return launch(address, '--entrypoint=/usr/bin/python3', tags['webtop'], '-I', '-B', '-c', FIXTURE, role)

    def proxy(target, role):
        mount = f'type=bind,src={folder}/{role}.json,dst=/config.json,readonly'
        return launch(target, '--mount', mount, tags['singbox'], '-c', '/config.json', 'run')

    firewall = launch('192.0.2.20', '-e', 'EGRESS_SERVER_IP=' + PROXY,
                      '-e', 'EGRESS_SERVER_PORT=' + values['EGRESS_SERVER_PORT'], tags['firewall'], firewall=True)
    for attempt in range(20):
        if not run('exec', firewall, 'sh', '/check.sh').returncode:
            break
        time.sleep(0.25)
    docker('exec', firewall, 'sh', '/check.sh')
    namespace = 'container:' + firewall
    dns = fixture('192.0.2.11', 'dns')
    origin = fixture(ORIGIN, 'origin')
    server = proxy(PROXY, 'server')
    client = proxy(namespace, 'client')
    desktop = launch(namespace, '--entrypoint=/bin/sleep', tags['webtop'], 'infinity')

    def http(container, host, proxied):
        options = ['--noproxy', '', '--proxy', 'http://127.0.0.1:2080'] if proxied else ['--noproxy', '*']
        return run('exec', container, '/usr/bin/curl', '-q', '-fsS', '--max-time', '4',
                   *options, f'http://{host}:8080/')

    def dns_probe(container):
        return docker('exec', container, '/usr/bin/python3', '-I', '-B', '-c', FIXTURE, 'probe').splitlines()

    def blocked_counts():
        return counters(docker('exec', firewall, 'iptables', '-nvxL', 'OUTPUT'))

    def direct_blocked():
        docker('exec', firewall, 'sh', '/check.sh')
        before = blocked_counts()
        require(http(desktop, ORIGIN, False).returncode == 28, 'Expected direct HTTP timeout')
        require(dns_probe(desktop) == ['blocked', 'blocked', 'blocked'], 'Unexpected direct DNS result')
        after = blocked_counts()
        require(all(after[key] > before[key] for key in before), 'Firewall hits not confirmed')

    def phase(name, lookup, literal, running=True):
        domain = name + '.test'
        before = blocked_counts()
        for host, expected in ((domain, lookup), (ORIGIN, literal)):
            response = http(desktop, host, True)
            if expected:
                require(response.returncode == 0 and response.stdout == PROXY, f'{name}: proxy path failed for {host}')
            else:
                failures = (22, 28, 52, 56) if running else (7,)
                require(response.returncode in failures and not response.stdout, f'{name}: unexpected proxy response')
        if lookup:
            require(f'dns {PROXY} {name}' in docker('logs', dns).splitlines(), 'No matching tunneled DNS request')
        require(before == blocked_counts(), 'Unexpected drop or DNS rejection during proxy requests')
        direct_blocked()
        require(docker('inspect', '--format', '{{.State.Running}}', client) == str(running).lower(), 'Client state changed')
        progress(name)

    wait_listener(origin, 'origin', ORIGIN, 8080, run)
    wait_listener(origin, 'DNS', '192.0.2.11', 53, run)
    wait_listener(origin, 'proxy server', PROXY, values['EGRESS_SERVER_PORT'], run)
    wait_listener(desktop, 'proxy client', '127.0.0.1', 2080, run)
    require(http(origin, ORIGIN, False).stdout == ORIGIN, 'Origin control failed')
    require(dns_probe(origin) == ['answered', 'answered', 'connected'], 'DNS control failed')
    phase('baseline', True, True)
    docker('stop', '-t', '2', dns)
    phase('dns-down', False, True)
    docker('start', dns)
    wait_listener(origin, 'DNS', '192.0.2.11', 53, run)
    phase('dns-restored', True, True)
    docker('stop', '-t', '2', server)
    phase('proxy-down', False, False)
    docker('start', server)
    wait_listener(origin, 'proxy server', PROXY, values['EGRESS_SERVER_PORT'], run)
    phase('proxy-restored', True, True)
    docker('stop', '-t', '2', client)
    phase('client-down', False, False, False)
    docker('start', client)
    wait_listener(desktop, 'proxy client', '127.0.0.1', 2080, run)
    phase('client-restored', True, True)


def main():
    import harbor
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--disposable-offline', type=Path, required=True)
    parser.add_argument('--links-only', action='store_true', help='Test the ARM64 relay in two networkless containers instead')
    args = parser.parse_args()
    os.umask(0o077)
    require(platform.system() == 'Linux' and os.getuid() and not harbor.probe_host.is_wsl(), 'Dedicated Linux guest required')
    require(all(verify.integrity(ROOT).values()), 'Source integrity failed')
    for name in ('.env', '.harbor', 'webtop-data', 'native-data', 'config/sing-box.json'):
        require(not os.path.lexists(ROOT / name), 'Fresh source directory required')
    require(not docker('ps', '-aq') and not docker('image', 'ls', '-aq'), 'Empty test engine required')
    architecture = {'x86_64': 'amd64', 'aarch64': 'arm64'}[platform.machine()]
    if args.links_only:
        require(architecture == 'arm64', 'Native links require ARM64')
    values = read_env(ROOT / '.env.example')
    values.update(EGRESS_MODE='shadowsocks', EGRESS_SERVER_IP=PROXY, DNS_UPSTREAM_IP='192.0.2.11',
                  SS_PASSWORD='AAAAAAAAAAAAAAAAAAAAAA==')
    with ExitStack() as cleanup:
        (ROOT / '.harbor').mkdir(mode=0o700)
        cleanup.callback((ROOT / '.harbor').rmdir)
        folder = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=ROOT / '.harbor')))
        if not args.links_only:
            configurations(folder, values)
        tags = offline.load_images(ROOT, args.disposable_offline, values, harbor.docker, print, architecture)
        cleanup.callback(docker, 'image', 'rm', *tags.values())
        if args.links_only:
            import link_lab
            link_lab.run(tags['webtop'], folder, cleanup, docker)
        else:
            run_trial(tags, folder, values, cleanup, harbor.docker, lambda name: print(name, 'passed', flush=True))
    require(not docker('ps', '-aq'), 'Unexpected containers after cleanup')


if __name__ == '__main__':
    main()
