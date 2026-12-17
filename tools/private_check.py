"""Verify trusted private exports locally; only explicit restore writes a staged copy."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tarfile

import snapshot
import verify


def tree_digest(archive, manifest):
    members = {}
    children = {}
    roots = {'.env', 'snapshot.json', 'webtop-data', 'native-data'}
    for item in archive:
        path = PurePosixPath(item.name)
        if (not path.parts or path.parts[0] != 'snapshot' or '..' in path.parts or str(path) != item.name
                or item.name in members or item.sparse is not None or item.size < 0
                or (not item.isfile() and item.size != 0)):
            raise ValueError('Invalid archive entry')
        if item.name == 'snapshot':
            if not item.isdir() or item.mode & 0o077:
                raise ValueError('Invalid root')
        else:
            parent = str(path.parent)
            if path.parts[1] not in roots or parent not in members or not members[parent].isdir():
                raise ValueError('Invalid archive path')
            children.setdefault(parent, []).append(item.name)
        members[item.name] = item
    for name in ('snapshot/webtop-data', 'snapshot/native-data'):
        if name in members and not members[name].isdir():
            raise ValueError('Expected a data directory')
    if 'snapshot/native-data' in members and members['snapshot/native-data'].mode & 0o077:
        raise ValueError('Unsafe data permissions')
    config = members['snapshot/.env']
    metadata = members['snapshot/snapshot.json']
    if (not config.isfile() or config.mode & 0o077 or not metadata.isfile()
            or not 0 < config.size <= 65536 or not 0 < metadata.size <= 4096):
        raise ValueError('Invalid snapshot headers')
    with archive.extractfile(metadata) as stream:
        record = json.load(stream)
    if (not isinstance(record, dict) or record.get('format') != 1
            or not re.fullmatch('[0-9a-f]{64}', record.get('deployment', ''))):
        raise ValueError('Unknown snapshot format')
    with archive.extractfile(config) as stream:
        deployment = hashlib.sha256(stream.read() + manifest).hexdigest()
    digest = hashlib.sha256()
    links = {}

    def visit(name):
        item = members[name]
        relative = name.removeprefix('snapshot/')
        extra = []
        if item.isdir():
            kind = stat.S_IFDIR
            for child in sorted(children.get(name, [])):
                visit(child)
        elif item.issym():
            kind = stat.S_IFLNK
            extra.append(item.linkname)
        elif item.isfile() or item.islnk():
            kind = stat.S_IFREG
            source = members[item.linkname] if item.islnk() else item
            if (not source.isfile() or source is metadata or (item.islnk() and (source is config or source.offset >= item.offset))
                    or (source.mode, source.uid, source.gid) != (item.mode, item.uid, item.gid)):
                raise ValueError('Invalid hard link')
            if source.name in links:
                extra.append(links[source.name])
            else:
                links[source.name] = relative
                content = hashlib.sha256()
                with archive.extractfile(source) as stream:
                    for block in iter(lambda: stream.read(1024**2), b''):
                        content.update(block)
                extra.append(content.hexdigest())
        else:
            raise ValueError('Unsupported file type')
        snapshot.hash_entry(digest, [relative, kind | item.mode, item.uid, item.gid, *extra])

    visit('snapshot/.env')
    visit('snapshot/webtop-data')
    if 'snapshot/native-data' in members:
        visit('snapshot/native-data')
    if digest.hexdigest() != record.get('sha256'):
        raise ValueError('Snapshot mismatch')
    return record if deployment == record['deployment'] else None


def native_layout(archive):
    previous = 'snapshot/webtop-data/projects'
    projects = 'snapshot/native-data/projects'
    downloads = 'snapshot/native-data/downloads'
    required = {previous, projects, downloads, projects + '/Downloads'}
    for item in archive.getmembers():
        if item.name in required:
            if not item.isdir() or (item.name in (projects, downloads) and item.mode & 0o077):
                return False
            required.remove(item.name)
        if item.name.startswith(previous + '/') and (item.name != previous + '/Downloads' or not item.isdir()):
            return False
        if item.name.startswith(projects + '/Downloads/'):
            return False
    return not required


def process(root, path, stage=None, native=False):
    try:
        match = re.fullmatch(r'harbor-private-([0-9a-f]{64})\.tar', path.name)
        if (not match or not path.is_absolute() or path.resolve() != path or path.is_relative_to(root)
                or not stat.S_ISREG(path.lstat().st_mode)):
            return 'file'
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                    or info.st_nlink != 1):
                return 'file'
            digest = hashlib.sha256()
            for block in iter(lambda: source.read(1024**2), b''):
                digest.update(block)
            if digest.hexdigest() != match[1]:
                return 'damaged'
            manifest = root / 'checksums.sha256'
            if manifest.is_symlink() or not manifest.is_file() or not all(verify.integrity(root).values()):
                return 'source'
            source.seek(0)
            with tarfile.open(fileobj=source, mode='r:') as archive:
                record = tree_digest(archive, manifest.read_bytes())
                if record is None:
                    return 'version_mismatch'
                if native and not native_layout(archive):
                    return 'layout'
                if stage is not None:
                    write_tree(archive, stage)
            current = path.lstat()
            if not os.path.samestat(info, current) or info.st_ctime_ns != current.st_ctime_ns:
                return 'changed'
            return record
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, OverflowError, EOFError, tarfile.TarError):
        return 'unconfirmed'


def check(root, path, native=False):
    result = process(root, path, native=native)
    return 'verified' if isinstance(result, dict) else result


def write_tree(archive, stage):
    directories = []
    for item in archive.getmembers():
        if item.name in ('snapshot', 'snapshot/snapshot.json'):
            continue
        if (item.uid, item.gid) != (os.getuid(), os.getgid()):
            raise snapshot.SnapshotError('Use the same regular-user UID/GID as the original backup.')
        target = stage / item.name.removeprefix('snapshot/')
        if item.isdir():
            target.mkdir(mode=0o700)
            directories.append((target, item))
            continue
        if item.issym():
            target.symlink_to(item.linkname)
            if os.chmod in os.supports_follow_symlinks:
                os.chmod(target, item.mode, follow_symlinks=False)
        elif item.islnk():
            os.link(stage / item.linkname.removeprefix('snapshot/'), target, follow_symlinks=False)
            continue
        elif item.isfile():
            with archive.extractfile(item) as source, target.open('xb') as output:
                shutil.copyfileobj(source, output, 1024**2)
            target.chmod(item.mode)
        else:
            raise ValueError('Unexpected entry')
        os.utime(target, (item.mtime, item.mtime), follow_symlinks=False)
    for target, item in reversed(directories):
        target.chmod(item.mode)
        os.utime(target, (item.mtime, item.mtime))


def load(root, path, stage):
    if not os.geteuid():
        raise snapshot.SnapshotError('Restore as a regular user, not root.')
    result = process(root, path, stage)
    if result == 'version_mismatch':
        raise snapshot.SnapshotError('Restore with the same-version source used at export.')
    if not isinstance(result, dict):
        raise snapshot.SnapshotError('Archive restore failed. Check the original name, digest, permissions and free space.')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    status = check(Path(__file__).resolve().parents[1], args.archive)
    print(json.dumps({'schema': 1, 'ok': status == 'verified', 'backup_check': status}))
    raise SystemExit(0 if status == 'verified' else 1)
