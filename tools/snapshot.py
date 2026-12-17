"""Offline, private snapshots. Never execute files from a backup."""
import ctypes
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path


class SnapshotError(Exception):
    pass


def fingerprint(root):
    return hashlib.sha256((root / '.env').read_bytes() + (root / 'checksums.sha256').read_bytes()).hexdigest()


def hash_entry(digest, meta):
    digest.update(json.dumps(meta, separators=(',', ':')).encode() + b'\n')


def destination(root, target):
    if not target.is_absolute() or target.is_symlink() or target.exists():
        raise SnapshotError('The target must be an absolute path that does not exist yet.')
    target = target.parent.resolve(strict=True) / target.name
    if target.is_relative_to(root) or target.name in ('', '..') or not target.parent.is_dir():
        raise SnapshotError('Choose a trusted private folder outside the project.')
    return target


def inspect_tree(source, output=None, names=None):
    if names is None:
        names = ['.env', 'webtop-data']
        native = source / 'native-data'
        if native.exists() or native.is_symlink():
            if native.is_symlink() or not native.is_dir() or native.stat().st_mode & 0o077:
                raise SnapshotError('The native app data folder must be a private regular folder.')
            names.append('native-data')
    digest = hashlib.sha256()
    links = {}
    counts = {'files': 0, 'bytes': 0, 'skipped_sockets': 0}

    def visit(path):
        relative = path.relative_to(source)
        target = output / relative if output else None
        info = path.lstat()
        if stat.S_ISSOCK(info.st_mode):
            counts['skipped_sockets'] += 1
            return
        meta = [str(relative), info.st_mode, info.st_uid, info.st_gid]
        if stat.S_ISLNK(info.st_mode):
            link = os.readlink(path)
            meta.append(link)
            if target:
                target.symlink_to(link)
                shutil.copystat(path, target, follow_symlinks=False)
        elif stat.S_ISDIR(info.st_mode):
            if path.is_mount():
                raise SnapshotError('The data contains separate mounts; check them separately before migrating.')
            if target:
                target.mkdir(mode=0o700)
            for child in sorted(path.iterdir()):
                visit(child)
            if target:
                shutil.copystat(path, target)
        elif stat.S_ISREG(info.st_mode):
            identity = (info.st_dev, info.st_ino)
            counts['files'] += 1
            if identity in links:
                meta.append(str(links[identity]))
                if target:
                    os.link(output / links[identity], target)
            else:
                if info.st_nlink > 1:
                    links[identity] = relative
                counts['bytes'] += info.st_size
                content = hashlib.sha256()
                with path.open('rb') as reader:
                    for chunk in iter(lambda: reader.read(1024 * 1024), b''):
                        content.update(chunk)
                meta.append(content.hexdigest())
                if target:
                    shutil.copy2(path, target)
        else:
            raise SnapshotError('The data contains unsupported special files; no copy was made.')
        hash_entry(digest, meta)

    for name in names:
        path = source / name
        if path.is_symlink() or (not path.is_file() if name == '.env' else not path.is_dir()):
            raise SnapshotError('The configuration or data folder is missing, or uses a symlink.')
        visit(path)
    return digest.hexdigest(), counts


def backup(root, target, stopped):
    target = destination(root, target)
    stopped()
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / 'private'
        stage.mkdir(mode=0o700)
        digest, counts = inspect_tree(root, stage)
        if inspect_tree(stage)[0] != digest:
            raise SnapshotError('Copy contents, permissions or UID/GID do not match; check the filesystem and owner.')
        stopped()
        metadata = {'format': 1, 'deployment': fingerprint(root), 'sha256': digest}
        (stage / 'snapshot.json').write_text(json.dumps(metadata) + '\n')
        stage.rename(target)
    return counts


def read_snapshot(root, source):
    if not source.is_absolute() or source.is_symlink() or not source.is_dir() or source.stat().st_mode & 0o077:
        raise SnapshotError('Give an absolute path to a private backup with permissions 700.')
    source = source.resolve()
    if source.is_relative_to(root) or root.is_relative_to(source) or (source / 'snapshot.json').is_symlink():
        raise SnapshotError('Source, target and the current project must be kept apart.')
    metadata = json.loads((source / 'snapshot.json').read_text())
    if not isinstance(metadata, dict) or metadata.get('format') != 1:
        raise SnapshotError('Unrecognized backup format.')
    return source, metadata


def publish_new(stage, target):
    libc = ctypes.CDLL(None)
    if sys.platform == 'linux' and hasattr(libc, 'renameat2'):
        current_directory, no_replace = -100, 1
        result = libc.renameat2(current_directory, os.fsencode(stage), current_directory, os.fsencode(target), no_replace)
    elif sys.platform == 'darwin':
        exclusive = 4
        result = libc.renamex_np(os.fsencode(stage), os.fsencode(target), exclusive)
    else:
        raise SnapshotError('This system does not support publishing without overwriting.')
    if result != 0:
        raise SnapshotError('Cannot publish the restore folder; make sure the target does not exist and the filesystem supports no-overwrite rename.')


def restore(root, source, target, configuration, archive_loader=None):
    target = destination(root, target)
    if not archive_loader:
        source, metadata = read_snapshot(root, source)
        if target.is_relative_to(source):
            raise SnapshotError('Restore outside the backup folder.')
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / 'deployment'
        stage.mkdir(mode=0o700)
        if archive_loader:
            metadata = archive_loader(root, source, stage)
        else:
            digest, counts = inspect_tree(source, stage)
            if metadata.get('sha256') != digest:
                raise SnapshotError('The backup contents changed; refusing to restore.')
        restored_digest, restored_counts = inspect_tree(stage)
        if metadata.get('sha256') != restored_digest:
            raise SnapshotError('The backup changed or the original permissions cannot be restored; refusing to restore.')
        manifest = root / 'checksums.sha256'
        shutil.copy2(manifest, stage / manifest.name)
        if metadata.get('deployment') != fingerprint(stage):
            raise SnapshotError('Needs exactly the same delivered version as the source workstation.')
        for line in manifest.read_text().splitlines():
            expected, name = line.split('  ', 1)
            path = Path(name)
            if path.is_absolute() or '..' in path.parts or path.parts[0] in ('.env', 'webtop-data', 'native-data', '.harbor'):
                raise SnapshotError('The delivery manifest contains an unsafe path.')
            output = stage / path
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / path, output)
            if hashlib.sha256(output.read_bytes()).hexdigest() != expected:
                raise SnapshotError('Template copy verification failed.')
        values, proxy = configuration(stage)
        owner = (stage / 'webtop-data').stat()
        if (owner.st_uid, owner.st_gid) != (int(values['SANDBOX_UID']), int(values['SANDBOX_GID'])):
            raise SnapshotError('The desktop owner does not match the configuration.')
        # Proxy credentials must stay private regardless of the caller's umask.
        descriptor = os.open(stage / 'config/sing-box.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, 'w') as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(proxy)
        (stage / '.harbor').mkdir(mode=0o700)
        (stage / '.harbor/install').write_text(fingerprint(stage))
        publish_new(stage, target)
    return restored_counts if archive_loader else counts
