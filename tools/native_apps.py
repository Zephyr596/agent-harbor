"""Stage verified ARM64 application files without running package scripts or starting services."""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile

import offline

ROOT = Path(__file__).resolve().parents[1]
APPS = {
    'chrome': ('google-chrome-stable', 'https://dl.google.com/linux/chrome/deb', 'opt/google/chrome/chrome'),
    'claude': ('claude-desktop', 'https://downloads.claude.ai/claude-desktop/apt/stable', 'usr/lib/claude-desktop/claude-desktop'),
}


def package(name):
    expected, base, _ = APPS[name]
    spec = json.loads((ROOT / 'apps-arm64.lock.json').read_bytes())[name]
    if (spec['architecture'] != 'arm64' or spec['package'] != expected or spec['size'] <= 0
            or not re.fullmatch(r'\d+(?:\.\d+){2,3}(?:-\d+)?', spec['version'])
            or not re.fullmatch('[a-f0-9]{64}', spec['sha256'])):
        raise ValueError('Unexpected native package: ' + name)
    url = f"{base}/pool/main/{expected[0]}/{expected}/{expected}_{spec['version']}_arm64.deb"
    return spec, url


def keyring_packages():
    packages = json.loads((ROOT / 'keyring-arm64.lock.json').read_bytes())
    if set(packages) != {'gnome-keyring', 'libgck-1-0', 'libgcr-base-3-1', 'libsecret-1-0', 'libsecret-common', 'libsecret-tools'}:
        raise ValueError('Unexpected keyring packages')
    for name, spec in packages.items():
        if (spec['architecture'] != ('all' if name == 'libsecret-common' else 'arm64')
                or not re.fullmatch('[a-f0-9]{64}', spec['sha256']) or spec['size'] <= 0
                or not re.fullmatch(r'pool/(main|universe)/[a-z0-9-]+/[a-z0-9-]+/[a-zA-Z0-9.+_~-]+\.deb', spec['filename'])
                or Path(spec['filename']).name != f"{name}_{spec['version']}_{spec['architecture']}.deb"):
            raise ValueError('Invalid keyring package')
        yield dict(spec, package=name), 'https://ports.ubuntu.com/ubuntu-ports/' + spec['filename']


def extract_deb(folder, stage, spec):
    name = spec['package']
    source = folder / spec['sha256']
    if source.is_symlink() or not source.is_file() or source.stat().st_size != spec['size']:
        raise ValueError('Missing or invalid package: ' + name)
    archive = stage / 'package.deb'
    shutil.copyfile(source, archive)
    offline.verified(stage, archive.name, spec['sha256'])
    for field in ('Package', 'Version', 'Architecture'):
        value = subprocess.check_output(['dpkg-deb', '-f', archive, field], text=True, timeout=15).strip()
        if value != spec[field.lower()]:
            raise ValueError('Unexpected package metadata: ' + field)
    tree = stage / 'extracted'
    subprocess.run(['dpkg-deb', '-x', archive, tree], check=True, timeout=180)
    return tree


def unpack_keyring(folder, stage):
    target = stage / 'keyring'
    target.mkdir(mode=0o700)
    files = {'gnome-keyring': 'bin/gnome-keyring-daemon', 'libsecret-tools': 'bin/secret-tool',
             'libsecret-1-0': 'lib/aarch64-linux-gnu/libsecret-1.so.0',
             'libgck-1-0': 'lib/aarch64-linux-gnu/libgck-1.so.0',
             'libgcr-base-3-1': 'lib/aarch64-linux-gnu/libgcr-base-3.so.1'}
    for spec, _ in keyring_packages():
        directory = stage / spec['package']
        directory.mkdir(mode=0o700)
        tree = extract_deb(folder, directory, spec)
        if spec['package'] not in files:
            continue
        source = tree / 'usr' / files[spec['package']]
        if not source.is_file() or not source.resolve().is_relative_to(tree):
            raise ValueError('Invalid keyring file')
        destination = target / source.name
        with source.open('rb') as binary, destination.open('xb') as output:
            shutil.copyfileobj(binary, output)
        destination.chmod(0o555)
    (target / 'passwd').write_text(f'harbor:x:{os.getuid()}:{os.getgid()}:Harbor:/config:/usr/sbin/nologin\n')
    return target


def unpack(folder, stage, name):
    spec, _ = package(name)
    tree = extract_deb(folder, stage, spec)
    binary = tree / APPS[name][2]
    if binary.resolve() != binary or not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError('Missing native executable')
    with binary.open('rb') as stream:
        header = stream.read(20)
    if header[:6] != b'\x7fELF\x02\x01' or header[18:20] != b'\xb7\x00':
        raise ValueError('Expected an ARM64 Linux executable')
    for path in binary.parent.rglob('*'):
        if path.is_symlink():
            if not path.resolve().is_relative_to(binary.parent):
                raise ValueError('External application symlink')
        elif path.stat().st_mode & 0o6000:
            path.chmod(path.stat().st_mode & 0o777)
    return binary.parent


def stage_apps(folder, target, names):
    if os.geteuid() == 0 or platform.system() != 'Linux' or platform.machine() != 'aarch64':
        raise ValueError('Requires a non-root Linux ARM64 user')
    if not target.is_absolute() or target.exists() or target.is_symlink() or target.resolve().is_relative_to(ROOT):
        raise ValueError('Use a new absolute destination outside the project')
    with tempfile.TemporaryDirectory(dir=target.parent.resolve(strict=True)) as temp:
        workspace = Path(temp)
        output = workspace / 'apps'
        output.mkdir(mode=0o700)
        for name in names:
            with tempfile.TemporaryDirectory(dir=workspace) as staging:
                unpack(folder, Path(staging), name).rename(output / name)
        output.rename(target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--with-claude', action='store_true')
    args = parser.parse_args()
    apps = ['chrome', 'claude'] if args.with_claude else ['chrome']
    try:
        stage_apps(args.folder, args.target, apps)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Native staging failed: {error}\n')
    print(json.dumps({'staged': apps, 'launched': False}))
