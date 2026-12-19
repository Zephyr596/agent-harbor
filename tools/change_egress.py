"""Replace an idle ARM64 workspace's egress or restore its last private configuration."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time

import harbor
import native_session
import offline
import rollback
import snapshot
import verify

FIELDS = {'EGRESS_MODE', 'EGRESS_SERVER_IP', 'EGRESS_SERVER_PORT', 'SS_PASSWORD', 'EXPECTED_EGRESS_IP',
          'DNS_UPSTREAM_IP', 'DNS_UPSTREAM_PORT'}


def require(condition):
    if not condition:
        raise ValueError('Egress transition refused')


def encode(values):
    return ''.join(f'{key}={value}\n' for key, value in values.items())


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def private(path):
    require(path.resolve() == path and path.is_file() and path.stat().st_uid == os.getuid()
            and not path.stat().st_mode & 0o077 and path.stat().st_nlink == 1)
    return path.read_text()


def replace(path, text):
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        stage = Path(folder) / 'next'
        with stage.open('x') as stream:
            stage.chmod(0o600)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stage, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def checked(result):
    require(result.returncode == 0)
    return result.stdout.strip()


def images():
    result = {}
    for service in harbor.SERVICES:
        tag, identity = checked(harbor.docker('inspect', '--format', '{{.Config.Image}} {{.Image}}',
                                              'sandbox-' + service)).split()
        result[service] = [tag, identity]
    return result


def pinned(references):
    require(set(references) == set(harbor.SERVICES))
    tags = {}
    for service, (tag, identity) in references.items():
        require(re.fullmatch(f'agent-harbor/{service}:[0-9a-f]{{32}}', tag))
        require(re.fullmatch('sha256:[0-9a-f]{64}', identity))
        require(service == 'firewall' or offline.matches(service, identity, 'arm64'))
        require(checked(harbor.docker('image', 'inspect', '--format', '{{.Id}}', tag)) == identity)
        tags[service] = tag
    return tags


def local_ready(root, values):
    deadline = time.monotonic() + 90
    while True:
        checks = {}
        try:
            verify.runtime(root, checks, False)
            if checks and all(checks.values()) and harbor.configuration()[0] == values:
                return
        except (RuntimeError, subprocess.TimeoutExpired):
            pass
        require(time.monotonic() < deadline)
        time.sleep(2)


def change(payload):
    root = harbor.ROOT
    state = root / '.harbor'
    journal = state / 'egress.json'
    marker = state / 'install'
    proxy = root / 'config/sing-box.json'
    env = root / '.env'
    require(state.resolve() == state and state.is_dir() and not state.stat().st_mode & 0o077)
    require(not rollback.pending(root).exists() and not rollback.pending(root).is_symlink())
    require(all(verify.integrity(root).values()))
    require((root / 'webtop-data').resolve() == root / 'webtop-data' and (root / 'webtop-data/.local/bin').is_dir())
    offline.project_mounts(root)
    require(checked(harbor.docker('version', '--format', '{{.Server.Version}} {{.Server.Arch}}')) == '29.5.2 arm64')
    names = checked(harbor.docker('ps', '-a', '--format', '{{.Names}}')).splitlines()
    require(not any(name.startswith('harbor-native-') for name in names))
    current, rendered = harbor.configuration()
    require(private(env) == encode(current))
    existing = private(proxy)
    installed = private(marker)
    manifest = (root / 'checksums.sha256').read_text()
    phase = harbor.egress_state()
    if phase != 'pending':
        require(installed == snapshot.fingerprint(root) and existing == rendered)
    if payload is not None:
        require(phase != 'pending' and isinstance(payload, dict) and payload.keys() == FIELDS)
        require(all(isinstance(value, str) for value in payload.values()))
        target = current | payload
        require(target != current)
        next_proxy = harbor.validate(target)
        native_session.workspace()
        record = dict(previous=current, after=digest(encode(target) + manifest), proxy=digest(next_proxy),
                      manifest=digest(manifest), images=images())
    else:
        record = json.loads(private(journal))
        require(record['phase'] in ('pending', 'previous') and record['manifest'] == digest(manifest))
        target = record['previous']
        require(isinstance(target, dict))
        next_proxy = harbor.validate(target)
        require(all(target[key] == current[key] for key in current.keys() - FIELDS))
        fingerprints = {record['after'], digest(encode(target) + manifest)}
        require(snapshot.fingerprint(root) in fingerprints and installed in fingerprints)
        require(digest(existing) in {record['proxy'], digest(next_proxy)})
        if phase == 'previous':
            require(installed == record['after'])
    require((int(target['SANDBOX_UID']), int(target['SANDBOX_GID'])) == (os.getuid(), os.getgid()))
    tags = pinned(record['images'])
    offline.desktop_mounts(root)
    services = harbor.inventory()
    require(phase == 'pending' or set(services) == set(harbor.SERVICES))
    replace(journal, json.dumps(record | {'phase': 'pending'}))
    if services:
        checked(harbor.compose('stop', timeout=120))
        harbor.require_stopped()
        checked(harbor.compose('rm', '-f', *services, timeout=120))
    require(not harbor.inventory())
    replace(env, encode(target))
    replace(proxy, next_proxy)
    replace(marker, snapshot.fingerprint(root))
    checked(harbor.compose('config', '--quiet'))
    offline.start_local(root, tags, harbor.compose, lambda stage: None, 'arm64')
    local_ready(root, target)
    if payload is None:
        journal.unlink()
    else:
        replace(journal, json.dumps(record | {'phase': 'previous'}))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=['replace', 'restore'])
    args = parser.parse_args()
    os.umask(0o077)
    try:
        require(platform.system() == 'Linux' and platform.machine() == 'aarch64' and os.getuid())
        payload = None
        if args.action == 'replace':
            raw = sys.stdin.buffer.read(4097)
            require(len(raw) <= 4096)
            payload = json.loads(raw)
            require(isinstance(payload, dict))
        with (harbor.ROOT / 'checksums.sha256').open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            change(payload)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError, harbor.Failure, KeyboardInterrupt):
        parser.exit(1, 'Egress operation did not finish. Check status.\n')
    print('local-ready')


if __name__ == '__main__':
    main()
