#!/usr/bin/env python3
"""Validate rendered templates with Docker, synthetic inputs and no host services."""
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from prepare import read_env
from package_release import public_files


def check_firewall(root, env, mode):
    name = 'harbor-firewall-test-' + uuid.uuid4().hex
    tag = name + ':local'
    subprocess.run(['docker', 'build', '--build-arg', 'BASE_IMAGE=' + env['FIREWALL_BASE_IMAGE'],
                    '-t', tag, str(root / 'firewall')], check=True)
    try:
        subprocess.run([
            'docker', 'run', '--name', name, '--network', 'none', '--cap-drop', 'ALL', '--cap-add', 'NET_ADMIN',
            '--security-opt', 'no-new-privileges:true', '--read-only', '--tmpfs', '/run:rw,noexec,nosuid,nodev',
            '-e', 'EGRESS_MODE=' + mode, '-e', 'EGRESS_SERVER_IP=' + env['EGRESS_SERVER_IP'],
            '-e', 'EGRESS_SERVER_PORT=' + env['EGRESS_SERVER_PORT'],
            '-e', 'DNS_UPSTREAM_IP=' + env['DNS_UPSTREAM_IP'], '-e', 'DNS_UPSTREAM_PORT=' + env['DNS_UPSTREAM_PORT'],
            '--entrypoint', 'sh', tag,
            '-ec', '''
            /start.sh &
            firewall=$!
            for attempt in 1 2 3 4 5; do
                kill -0 "$firewall" || exit 1
                if sh /check.sh; then break; fi
                sleep 1
            done
            sh /check.sh
            iptables -D OUTPUT -p udp --dport 53 -j REJECT
            if sh /check.sh; then exit 1; fi
            '''
        ], check=True, timeout=60)
    finally:
        subprocess.run(['docker', 'rm', '-f', name], check=False, timeout=30)
        subprocess.run(['docker', 'image', 'rm', tag], check=True)


def main():
    source = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='agent-harbor-template-') as temp:
        root = Path(temp) / 'deployment'
        for name, data, mode in public_files(source):
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(mode)
        example = (root / '.env.example').read_text()
        # Render both modes; the firewall test below uses the Shadowsocks settings.
        (root / '.env').write_text(example)
        subprocess.run([sys.executable, str(root / 'tools/prepare.py'), '--config-only'], check=True)
        subprocess.run(['docker', 'compose', '--project-directory', str(root), 'config', '--quiet'], check=True)
        direct_path = root / 'direct.validation.json'
        (root / 'config/sing-box.json').rename(direct_path)
        env_text = example.replace('EGRESS_MODE=direct', 'EGRESS_MODE=shadowsocks').replace(
            'EGRESS_SERVER_IP=\n', 'EGRESS_SERVER_IP=192.0.2.10\n').replace(
            'SS_PASSWORD=\n', 'SS_PASSWORD=AAAAAAAAAAAAAAAAAAAAAA==\n')
        (root / '.env').write_text(env_text)
        subprocess.run([sys.executable, str(root / 'tools/prepare.py'), '--config-only'], check=True)
        subprocess.run([sys.executable, str(root / 'tools/prepare.py')], check=True)
        subprocess.run(['docker', 'compose', '--project-directory', str(root), 'config', '--quiet'], check=True)
        subprocess.run(['docker', 'compose', '--project-directory', str(root), '-f',
                        str(root / 'compose.yaml'), '-f', str(root / 'compose.gpu.yaml'),
                        'config', '--quiet'], check=True)
        env = read_env(root / '.env')
        check_firewall(root, env, 'shadowsocks')
        check_firewall(root, env, 'direct')
        server = json.loads((root / 'server/sing-box.shadowsocks.example.json').read_text())
        server['inbounds'][0]['password'] = 'AAAAAAAAAAAAAAAAAAAAAA=='
        server_path = root / 'server.validation.json'
        server_path.write_text(json.dumps(server))
        server_path.chmod(0o600)
        for path in [root / 'config/sing-box.json', direct_path, server_path]:
            subprocess.run([
                'docker', 'run', '--rm', '--network', 'none', '--cap-drop', 'ALL',
                '--security-opt', 'no-new-privileges:true', '--read-only',
                '--user', str(os.getuid()) + ':' + str(os.getgid()),
                '--mount', 'type=bind,src=' + str(path) + ',dst=/config.json,readonly',
                env['SINGBOX_IMAGE'], '-c', '/config.json', 'check',
            ], check=True)
        print('Compose, isolated firewall (both egress modes) and sing-box client/server template checks passed')


if __name__ == '__main__':
    main()
