"""Compare local evidence across an operator-managed host reboot."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time


class EvidenceError(Exception):
    pass


def identities():
    machine = Path('/etc/machine-id').read_text().strip()
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip().replace('-', '')
    if not all(re.fullmatch('[0-9a-f]{32}', value) and int(value, 16) for value in (machine, boot)):
        raise EvidenceError('Cannot confirm the host and boot identifier.')
    return machine, boot


def digest(salt, value):
    return hashlib.sha256((salt + ':' + value).encode()).hexdigest()


def matches_fixture(root):
    actual = root / 'webtop-data/projects/harbor-check.csv'
    expected = (root / 'validation/harbor-check.csv').read_bytes()
    if actual.resolve() != actual or not actual.is_file() or actual.stat().st_size != len(expected):
        return False
    with actual.open('rb') as stream:
        return stream.read(len(expected) + 1) == expected


def collect(root, args, report, fingerprint, diagnose, read_apps):
    before = args.phase == 'before-reboot'
    mode = 'runtime' if args.runtime else 'local'
    folder = root / '.harbor/acceptance'
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_mode & 0o077 or folder.stat().st_uid != os.geteuid():
        raise EvidenceError('The acceptance folder must be a private folder of the current user.')
    target = folder / (args.run_id + '.json')
    if target.is_symlink() or (before and target.exists()):
        raise EvidenceError('A record exists or the path is unsafe; choose a new acceptance run ID.')
    machine, boot = identities()
    checks = report['checks']
    report.update(phase=args.phase, run_id=args.run_id, mode=mode)
    if before:
        salt = secrets.token_hex(16)
    else:
        if not target.is_file() or target.stat().st_mode & 0o077:
            raise EvidenceError('No private baseline with this ID; finish the pre-reboot check first.')
        previous = json.loads(target.read_text())
        if (not isinstance(previous, dict) or previous.get('schema') != 1 or previous.get('mode') != mode
                or not re.fullmatch('[a-f0-9]{32}', str(previous.get('salt')))
                or not all(re.fullmatch('[a-f0-9]{64}', str(previous.get(key))) for key in ('machine', 'deployment', 'boot'))
                or not isinstance(previous.get('versions'), dict)):
            raise EvidenceError('Baseline format or check mode does not match.')
        salt = previous['salt']
        checks.update(same_host=previous['machine'] == digest(salt, machine),
                      same_deployment=previous['deployment'] == digest(salt, fingerprint),
                      boot_changed=previous['boot'] != digest(salt, boot))
        if not all(checks.values()):
            raise EvidenceError('Needs the same host, the same deployment and a different boot identifier. Restarting containers alone does not pass.')
    diagnose(mode, report)
    read_apps(report)
    checks['fixture_matches'] = matches_fixture(root)
    checks['desktop_available'] = report['desktop_ready'] and not report['busy']
    checks['keyring_installed'] = report['keyring']
    versions = {}
    for name in ('chrome', 'claude'):
        app = report[name]
        checks[name + '_ready'] = app['installed'] and app['running'] and not app['recovery'] and bool(app['version'])
        versions[name] = app['version']
    if not before:
        checks['versions_match'] = previous['versions'] == versions
    if not all(checks.values()):
        raise EvidenceError('Check the test sheet, desktop readiness, both app windows, versions and keyring install.')
    if before:
        record = {'schema': 1, 'mode': mode, 'salt': salt, 'time': int(time.time()), 'versions': versions,
                  'machine': digest(salt, machine), 'boot': digest(salt, boot), 'deployment': digest(salt, fingerprint)}
        with tempfile.NamedTemporaryFile(mode='w', dir=folder) as output:
            json.dump(record, output)
            output.flush()
            os.link(output.name, target)
        report['next'] = 'Baseline saved. Only an administrator reboots the test host, in an authorized maintenance window.'
    else:
        report['next'] = 'Post-reboot sample passed. Network during the whole boot, keyring unlock, app sign-in and client operations still need manual verification.'
