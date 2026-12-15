"""Create the dedicated AgentHarbor-Lab WSL 2 guest from a pinned Ubuntu image, after explicit consent.

Removes the need for users to bring their own prepared root filesystem. The official Canonical
Ubuntu 24.04 WSL image is downloaded over HTTPS and checked against a pinned SHA-256 and size,
imported under the exact dedicated name, then provisioned as root with packages from a fixed
Ubuntu snapshot. The result must satisfy the same settings that tools/wsl_image.py enforces.
Never touches the default or any other distribution, never unregisters on failure.
"""
import gzip
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import urllib.request

import probe_host
import wsl_image

DISTRO = 'AgentHarbor-Lab'
IMAGE_NAME = 'ubuntu-noble-wsl-amd64-wsl.rootfs.tar.gz'
IMAGE_URL = 'https://cloud-images.ubuntu.com/wsl/releases/24.04/20240423/' + IMAGE_NAME
IMAGE_SHA256 = '8251e27ffff381a4af5f41dcb94d867de3e0d9774a9241908ab34555d99315ea'
IMAGE_BYTES = 356739129
SNAPSHOT = '20261201T000000Z'
PACKAGES = ('docker.io', 'docker-compose-v2', 'python3', 'curl', 'ca-certificates')
USER = 'harbor'
MIN_FREE = 16 * 1024**3
CHUNK = 1024**2
WSL_CONF = ('[boot]\nsystemd=true\n\n[user]\ndefault=' + USER + '\n\n[automount]\nenabled=false\nmountFsTab=false\n\n'
            '[interop]\nenabled=false\nappendWindowsPath=false\n')
PROVISION = f'''set -eu
umask 022
exec >/var/log/agent-harbor-provision.log 2>&1
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
test "$(id -u)" = 0
test "$(uname -m)" = x86_64
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04
if id {USER} >/dev/null 2>&1; then exit 3; fi
apt-get -o APT::Snapshot={SNAPSHOT} -o Acquire::Retries=3 update
apt-get -o APT::Snapshot={SNAPSHOT} -o Acquire::Retries=3 -y --no-install-recommends install {' '.join(PACKAGES)}
useradd --create-home --shell /bin/bash --user-group --groups docker {USER}
passwd --lock {USER}
systemctl enable docker.service docker.socket
cat > /etc/wsl.conf.harbor <<'HARBOR_WSL_CONF'
{WSL_CONF}HARBOR_WSL_CONF
chmod 0644 /etc/wsl.conf.harbor
mv /etc/wsl.conf.harbor /etc/wsl.conf
apt-get clean
'''
ERRORS = ('requires_windows_x64', 'wsl_missing', 'distro_exists', 'import_directory', 'import_space',
          'download_incomplete', 'image_unconfirmed', 'probe_incomplete', 'import_unconfirmed', 'provision_failed')


def names(raw):
    encoding = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-16-le' if b'\0' in raw else 'utf-8-sig'
    return [line.strip() for line in raw.decode(encoding).splitlines() if line.strip()]


def wsl(executable, *arguments, source=b'', timeout=60):
    result = subprocess.run([str(executable), *arguments], input=source, capture_output=True, check=True,
                            timeout=timeout, cwd=executable.parent)
    if len(result.stdout) > 65536:
        raise ValueError('Unexpected output')
    return result.stdout


def digest_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def fetch_image(folder, opener=urllib.request.urlopen):
    """Return the verified image in folder, downloading it once if absent. Never trusts a partial file."""
    image = folder / IMAGE_NAME
    if image.exists():
        if image.is_symlink() or not image.is_file() or image.stat().st_size != IMAGE_BYTES or digest_file(image) != IMAGE_SHA256:
            raise ValueError('Existing image does not match the pinned digest')
        return image
    partial = folder / (IMAGE_NAME + '.partial')
    digest, size = hashlib.sha256(), 0
    try:
        with opener(IMAGE_URL, timeout=60) as response, partial.open('wb') as output:
            while block := response.read(CHUNK):
                size += len(block)
                if size > IMAGE_BYTES:
                    raise ValueError('Unexpected image size')
                digest.update(block)
                output.write(block)
        if size != IMAGE_BYTES or digest.hexdigest() != IMAGE_SHA256:
            raise ValueError('Image digest mismatch')
        partial.rename(image)
    finally:
        if partial.exists():
            partial.unlink()
    return image


def prepare_guest(folder, opener=urllib.request.urlopen):
    report = dict(schema=1, deployment=False, ok=False, next='stop', attempted=False, registered=False, provisioned=False)
    if platform.system() != 'Windows' or platform.machine().lower() not in ('amd64', 'x86_64'):
        return report | {'error': 'requires_windows_x64'}
    executable = probe_host.wsl_executable()
    if not executable:
        return report | {'error': 'wsl_missing'}
    target = folder / DISTRO
    failure = 'import_directory'
    try:
        if not wsl_image.local_path(folder) or not folder.is_dir() or os.path.lexists(target):
            return report | {'error': failure}
        failure = 'probe_incomplete'
        before = names(wsl(executable, '--list', '--quiet'))
        if any(name.casefold() == DISTRO.casefold() for name in before):
            return report | {'error': 'distro_exists'}
        if shutil.disk_usage(folder).free < MIN_FREE:
            return report | {'error': 'import_space'}
        failure = 'download_incomplete'
        try:
            image = fetch_image(folder, opener)
        except ValueError:
            return report | {'error': 'image_unconfirmed'}
        failure = 'import_unconfirmed'
        with tempfile.TemporaryDirectory(dir=folder, prefix='.harbor-guest-') as temporary:
            archive = Path(temporary) / 'rootfs.tar'
            with gzip.open(image, 'rb') as source, archive.open('xb') as output:
                shutil.copyfileobj(source, output, CHUNK)
            if not wsl_image.local_path(folder) or os.path.lexists(target):
                return report | {'error': 'import_directory'}
            target.mkdir(mode=0o700)
            report['attempted'] = True
            wsl(executable, '--import', DISTRO, str(target), str(archive), '--version', '2', timeout=1200)
        after = names(wsl(executable, '--list', '--quiet'))
        if sorted(after) != sorted([*before, DISTRO]):
            return report | {'error': failure}
        report['registered'] = True
        failure = 'provision_failed'
        wsl(executable, '--distribution', DISTRO, '--user', 'root', '--cd', '/', '--exec', '/bin/sh', '-s',
            source=PROVISION.encode(), timeout=1800)
        wsl(executable, '--terminate', DISTRO, timeout=120)
        report['provisioned'] = True
        return report | {'ok': True, 'next': 'status'}
    except (OSError, ValueError, EOFError, subprocess.SubprocessError):
        return report | {'error': failure}
