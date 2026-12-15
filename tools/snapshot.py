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
        raise SnapshotError('目标须为尚不存在的绝对路径。')
    target = target.parent.resolve(strict=True) / target.name
    if target.is_relative_to(root) or target.name in ('', '..') or not target.parent.is_dir():
        raise SnapshotError('请在项目外选择可信的私有目录。')
    return target


def inspect_tree(source, output=None, names=None):
    if names is None:
        names = ['.env', 'webtop-data']
        native = source / 'native-data'
        if native.exists() or native.is_symlink():
            if native.is_symlink() or not native.is_dir() or native.stat().st_mode & 0o077:
                raise SnapshotError('原生应用资料目录必须为私有普通目录。')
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
                raise SnapshotError('数据内有独立挂载，请单独核对后迁移。')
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
            raise SnapshotError('数据包含不支持的特殊文件，未生成副本。')
        hash_entry(digest, meta)

    for name in names:
        path = source / name
        if path.is_symlink() or (not path.is_file() if name == '.env' else not path.is_dir()):
            raise SnapshotError('配置或数据目录缺失，或使用了符号链接。')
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
            raise SnapshotError('副本内容、权限或 UID/GID 不一致，请核对文件系统和所有者。')
        stopped()
        metadata = {'format': 1, 'deployment': fingerprint(root), 'sha256': digest}
        (stage / 'snapshot.json').write_text(json.dumps(metadata) + '\n')
        stage.rename(target)
    return counts


def read_snapshot(root, source):
    if not source.is_absolute() or source.is_symlink() or not source.is_dir() or source.stat().st_mode & 0o077:
        raise SnapshotError('请指定权限为 700 的私有备份绝对路径。')
    source = source.resolve()
    if source.is_relative_to(root) or root.is_relative_to(source) or (source / 'snapshot.json').is_symlink():
        raise SnapshotError('源、目标和当前项目必须分开存放。')
    metadata = json.loads((source / 'snapshot.json').read_text())
    if not isinstance(metadata, dict) or metadata.get('format') != 1:
        raise SnapshotError('无法识别备份格式。')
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
        raise SnapshotError('当前系统不支持无覆盖发布。')
    if result != 0:
        raise SnapshotError('无法发布恢复目录，请确认目标不存在且文件系统支持无覆盖重命名。')


def restore(root, source, target, configuration, archive_loader=None):
    target = destination(root, target)
    if not archive_loader:
        source, metadata = read_snapshot(root, source)
        if target.is_relative_to(source):
            raise SnapshotError('请在备份目录外恢复。')
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / 'deployment'
        stage.mkdir(mode=0o700)
        if archive_loader:
            metadata = archive_loader(root, source, stage)
        else:
            digest, counts = inspect_tree(source, stage)
            if metadata.get('sha256') != digest:
                raise SnapshotError('备份内容已变化，拒绝恢复。')
        restored_digest, restored_counts = inspect_tree(stage)
        if metadata.get('sha256') != restored_digest:
            raise SnapshotError('备份已变化或无法还原原有权限，拒绝恢复。')
        manifest = root / 'checksums.sha256'
        shutil.copy2(manifest, stage / manifest.name)
        if metadata.get('deployment') != fingerprint(stage):
            raise SnapshotError('需要与源工作站完全相同的交付版本。')
        for line in manifest.read_text().splitlines():
            expected, name = line.split('  ', 1)
            path = Path(name)
            if path.is_absolute() or '..' in path.parts or path.parts[0] in ('.env', 'webtop-data', 'native-data', '.harbor'):
                raise SnapshotError('交付清单包含不安全的路径。')
            output = stage / path
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / path, output)
            if hashlib.sha256(output.read_bytes()).hexdigest() != expected:
                raise SnapshotError('模板复制校验失败。')
        values, proxy = configuration(stage)
        owner = (stage / 'webtop-data').stat()
        if (owner.st_uid, owner.st_gid) != (int(values['SANDBOX_UID']), int(values['SANDBOX_GID'])):
            raise SnapshotError('桌面所有者与配置不一致。')
        # Proxy credentials must stay private regardless of the caller's umask.
        descriptor = os.open(stage / 'config/sing-box.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, 'w') as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(proxy)
        (stage / '.harbor').mkdir(mode=0o700)
        (stage / '.harbor/install').write_text(fingerprint(stage))
        publish_new(stage, target)
    return restored_counts if archive_loader else counts
