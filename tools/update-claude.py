#!/usr/bin/env python3
"""Apply the repository-reviewed Claude package inside the existing user PRoot.

No rootfs replacement, automatic latest-version lookup, or real root required.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.request

HOME = Path('/config')
ROOT = HOME / 'proot-apps/ghcr.io_linuxserver_proot-apps_claude'
PROOT = str(HOME / '.local/bin/proot')
PACKAGE_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'


def run(*args, **kwargs):
    # dpkg needs the guest's sbin tools even when launched by the desktop panel.
    return subprocess.run([PROOT, '-0', '-R', str(ROOT), '/usr/bin/env',
                           'PATH=' + PACKAGE_PATH, *args], check=True, **kwargs)


def claude_running():
    for entry in Path('/proc').glob('[0-9]*/comm'):
        try:
            if entry.stat().st_uid == os.getuid() and entry.read_text().strip() == 'claude-desktop':
                return True
        except OSError:
            pass
    return False


def validate_plan(plan):
    """apt's machine-oriented simulation lines must change only Claude."""
    changes = [line.split() for line in plan.splitlines() if line.startswith(('Inst ', 'Remv ', 'Conf '))]
    if not any(row[0] == 'Inst' and row[1] in {'claude-desktop', 'claude-desktop:amd64'} for row in changes):
        raise ValueError('The simulated install did not upgrade Claude; check the log.')
    if any(row[0] == 'Remv' or row[1] not in {'claude-desktop', 'claude-desktop:amd64'} for row in changes):
        raise ValueError('The dependency plan would change other packages; an administrator must check it. Update not installed.')


def download(spec, target):
    url = 'https://downloads.claude.ai/claude-desktop/apt/stable/' + spec['filename']
    cached = HOME / '.cache/sandbox-claude-update' / (spec['sha256'] + '.deb')
    if cached.is_file():
        print('Verifying the pre-staged official installer…', flush=True)
        source = cached.open('rb')
    else:
        source = urllib.request.urlopen(url, timeout=60)
    digest = hashlib.sha256()
    total = 0
    with source as response, target.open('wb') as output:
        for block in iter(lambda: response.read(1024 * 1024), b''):
            total += len(block)
            if total > spec['size']:
                raise ValueError('The installer exceeds the pinned size.')
            output.write(block)
            digest.update(block)
    if total != spec['size'] or digest.hexdigest() != spec['sha256']:
        target.unlink()
        raise ValueError('Installer verification failed; update not installed.')


def compare_scripts(control):
    for name in ('preinst', 'postinst', 'prerm', 'postrm', 'config', 'triggers'):
        old = ROOT / ('var/lib/dpkg/info/claude-desktop.' + name)
        new = control / name
        if (old.read_bytes() if old.exists() else b'') != (new.read_bytes() if new.exists() else b''):
            raise ValueError('Maintainer script changed: ' + name + '; needs a separate review. Update not installed.')


def main():
    if os.geteuid() == 0:
        raise SystemExit('Run as the ordinary Webtop user, not root')
    os.umask(0o077)
    os.environ.update(DEBIAN_FRONTEND='noninteractive', LC_ALL='C')
    if not os.environ.get('HTTPS_PROXY') and not os.environ.get('https_proxy'):
        raise SystemExit('The configured HTTP proxy environment is required')
    if not (ROOT / 'SHALAYER').is_file() or (ROOT / 'DOWNLOADING').exists():
        raise SystemExit('Finish the baseline Claude install first.')
    marker = HOME / '.local/state/sandbox-apps/claude.updating'
    if marker.exists():
        raise SystemExit('The previous update has not finished; check the log and backup and recover as the guide describes.')
    cache = HOME / '.cache/sandbox-claude-update'
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    cache.chmod(0o700)
    with (cache / 'update.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if claude_running():
            raise SystemExit('Quit Claude normally from its menu, then update. The app is not ended automatically.')
        spec = json.loads((HOME / '.local/share/sandbox/claude-update.lock.json').read_text())
        current = run('/usr/bin/dpkg-query', '-W', '-f=${Version}', 'claude-desktop', capture_output=True, text=True).stdout
        if current == spec['version']:
            print('Already at the version verified in the repository: ' + current, flush=True)
            return
        newer = subprocess.run([PROOT, '-R', str(ROOT), '/usr/bin/dpkg', '--compare-versions', current, 'gt', spec['version']])
        if newer.returncode == 0:
            raise SystemExit('The current version is newer; it will not be downgraded to the version verified in the repository.')
        if newer.returncode != 1:
            raise SystemExit('Cannot compare versions; not updated.')
        with tempfile.TemporaryDirectory(prefix='package-', dir=cache) as temporary:
            folder = Path(temporary)
            deb = folder / 'claude-desktop.deb'
            print('Downloading and verifying Claude ' + spec['version'] + '…', flush=True)
            download(spec, deb)
            fields = run('/usr/bin/dpkg-deb', '-f', str(deb), 'Package', 'Version', 'Architecture', capture_output=True, text=True).stdout
            expected = {'Package: claude-desktop', 'Version: ' + spec['version'], 'Architecture: ' + spec['architecture']}
            if set(fields.strip().splitlines()) != expected:
                raise ValueError('The installer identity does not match the pinned version.')
            control = folder / 'control'
            run('/usr/bin/dpkg-deb', '-e', str(deb), str(control))
            compare_scripts(control)
            audit = run('/usr/bin/dpkg', '--audit', capture_output=True, text=True).stdout
            if audit.strip():
                raise ValueError('The app layer has an unfinished package operation; check dpkg --audit first.')
            plan = run('/usr/bin/apt-get', '-s', '--no-install-recommends', 'install', str(deb), capture_output=True, text=True).stdout
            print(plan, flush=True)
            validate_plan(plan)
            if claude_running():
                raise ValueError('Claude was reopened; quit it and try again.')
            backups = HOME / '.local/state/sandbox-backups'
            backups.mkdir(parents=True, exist_ok=True, mode=0o700)
            backups.chmod(0o700)
            backup = backups / ('claude-' + time.strftime('%Y%m%d-%H%M%S') + '.tar.gz')
            paths = [ROOT.relative_to(HOME), Path('.config/Claude'), Path('.local/share/keyrings'),
                     Path('.local/bin/sandbox-claude-desktop'), Path('.local/share/dbus-1/services'),
                     Path('.local/share/applications'), Path('.config/mimeapps.list')]
            paths = [str(path) for path in paths if (HOME / path).exists()]
            marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            marker.write_text(str(backup) + '\n')
            if claude_running():
                marker.unlink()
                raise ValueError('Claude was reopened; quit it and try again.')
            # Reserve the private archive exclusively; never overwrite an earlier backup.
            with backup.open('xb') as output:
                print('Backing up the app layer and personal state: ' + str(backup), flush=True)
                subprocess.run(['tar', '-czf', '-', '-C', str(HOME), *paths], stdout=output, check=True)
            backup.chmod(0o600)
            protected = [ROOT / 'usr/bin/xdg-open', HOME / '.local/bin/sandbox-claude-desktop']
            before = {path: path.read_bytes() for path in protected if path.exists()}
            print('Backup done. Installing the update; if it fails, keep the backup and recover as the guide describes.', flush=True)
            run('/usr/bin/dpkg', '--force-confold', '-i', str(deb))
            audit = run('/usr/bin/dpkg', '--audit', capture_output=True, text=True).stdout
            if audit.strip():
                raise ValueError('dpkg audit reported problems after install; check the log and backup.')
            for path, data in before.items():
                if path.read_bytes() != data:
                    path.write_bytes(data)
                    print('Restored the proxy/authorization redirect entry: ' + str(path), flush=True)
            installed = run('/usr/bin/dpkg-query', '-W', '-f=${Version}', 'claude-desktop', capture_output=True, text=True).stdout
            if installed != spec['version']:
                raise ValueError('The installed version does not match; check the backup.')
            marker.unlink()
            print('Update done: ' + installed + '. Open Claude and check sign-in.', flush=True)


if __name__ == '__main__':
    main()
