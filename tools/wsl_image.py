"""Inspect a trusted, prepared WSL root filesystem without extracting it."""
import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tarfile

import bundle_check


def local_path(path):
    if not path.is_absolute() or str(path).startswith('\\\\'):
        return False
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            return False
    return (path.resolve(strict=True) == path and not path.is_relative_to(bundle_check.ROOT)
            and not any(bundle_check.reparse_point(item.lstat()) for item in (path, *path.parents)))


def check_settings(files):
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(files['etc/wsl.conf'])
    if config.defaults() or set(config.sections()) != {'boot', 'user', 'automount', 'interop'}:
        raise ValueError('Unexpected WSL settings')
    user = config['user']['default']
    if not re.fullmatch('[a-z][a-z0-9_-]{0,30}', user) or user == 'root':
        raise ValueError('Invalid default user')
    expected = {'boot': {'systemd': 'true'}, 'user': {'default': user},
                'automount': {'enabled': 'false', 'mountfstab': 'false'},
                'interop': {'enabled': 'false', 'appendwindowspath': 'false'}}
    if any(dict(config[section]) != values for section, values in expected.items()):
        raise ValueError('Unexpected WSL settings')
    entries = [line.split(':') for line in files['etc/passwd'].splitlines() if line.startswith(user + ':')]
    if len(entries) != 1 or len(entries[0]) != 7:
        raise ValueError('Missing default user')
    account = entries[0]
    if min(int(account[2]), int(account[3])) <= 0 or account[5] != '/home/' + user:
        raise ValueError('Expected ordinary user')
    release = files['usr/lib/os-release'].splitlines()
    if 'ID=ubuntu' not in release or not {'VERSION_ID=24.04', 'VERSION_ID="24.04"'}.intersection(release):
        raise ValueError('Expected Ubuntu 24.04')


def inspect_tar(stream):
    files = {}
    required = {'etc/wsl.conf', 'etc/passwd', 'usr/lib/os-release', 'usr/bin/docker', 'usr/bin/curl',
                'usr/bin/python3.12', 'usr/lib/systemd/systemd'}
    with tarfile.open(fileobj=stream, mode='r:') as archive:
        for entry in archive:
            name = entry.name.removeprefix('./').rstrip('/')
            if name == '.' and entry.isdir():
                continue
            if not name or any(part in ('', '.', '..') for part in name.split('/')) or '\\' in name:
                raise ValueError('Unexpected archive path')
            if name not in required:
                continue
            if name in files or not entry.isfile() or entry.uid or entry.mode & 0o022:
                raise ValueError('Invalid required file')
            if name.startswith('usr/bin/') or name.endswith('/systemd'):
                if not entry.mode & 0o111:
                    raise ValueError('Expected executable')
                header = archive.extractfile(entry).read(20)
                if header[:6] != b'\x7fELF\x02\x01' or header[18:20] != b'\x3e\x00':
                    raise ValueError('Expected Linux x64 binary')
                files[name] = True
            else:
                if not 0 < entry.size <= 65536:
                    raise ValueError('Unexpected settings size')
                files[name] = archive.extractfile(entry).read().decode('utf-8')
    if required != files.keys():
        raise ValueError('Incomplete image')
    check_settings(files)


def verify(image, expected, snapshot=None):
    if (not re.fullmatch('[0-9a-fA-F]{64}', expected) or image.suffix.lower() != '.tar'
            or not local_path(image)):
        raise ValueError('Expected local tar and independent digest')
    info = image.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or bundle_check.reparse_point(info)
            or not 0 < info.st_size <= 8 * 1024**3):
        raise ValueError('Unexpected image')
    digest = hashlib.sha256()
    with image.open('rb') as source:
        if not os.path.samestat(info, os.fstat(source.fileno())):
            raise ValueError('Image changed')
        while block := source.read(1024**2):
            digest.update(block)
            if snapshot is not None:
                snapshot.write(block)
        if digest.hexdigest() != expected.lower() or source.tell() != info.st_size:
            raise ValueError('Image digest mismatch')
        stream = source if snapshot is None else snapshot
        stream.seek(0)
        inspect_tar(stream)
        stream.seek(0)
    return info.st_size


IMAGE_ERRORS = (OSError, ValueError, KeyError, configparser.Error, tarfile.TarError, OverflowError, RuntimeError)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('image', type=Path)
    parser.add_argument('--sha256', required=True)
    args = parser.parse_args()
    try:
        size = verify(args.image, args.sha256)
    except IMAGE_ERRORS:
        print(json.dumps(dict(ok=False, error='image_unconfirmed', imported=False)))
        raise SystemExit(1)
    print(json.dumps(dict(ok=True, bytes=size, imported=False)))
