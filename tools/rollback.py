"""Offline Claude application-layer rollback, never extracting guest-created archives."""
import json
from pathlib import Path
import re
import tempfile
import uuid

from snapshot import SnapshotError, fingerprint, inspect_tree, read_snapshot

LAYER = Path('webtop-data/proot-apps/ghcr.io_linuxserver_proot-apps_claude')
MARKER = Path('webtop-data/.local/state/sandbox-apps/claude.updating')


def checked(root, relative):
    path = root / relative
    if path.resolve() != path:
        raise SnapshotError('应用目录或更新记录经过符号链接，拒绝切换。')
    return path


def validate_layer(root, layer):
    expected = json.loads((root / 'apps.lock.json').read_text())['claude']['layer_digest']
    if checked(layer, 'SHALAYER').read_text().strip() != expected or (layer / 'DOWNLOADING').exists():
        raise SnapshotError('快照中 Claude 应用层与固定基线不符或安装未完成。')
    status = checked(layer, 'var/lib/dpkg/status').read_text()
    for paragraph in status.split('\n\n'):
        fields = dict(line.split(': ', 1) for line in paragraph.splitlines() if ': ' in line and not line.startswith(' '))
        if fields.get('Package') == 'claude-desktop' and fields.get('Status') == 'install ok installed':
            version = fields.get('Version', '')
            if re.fullmatch(r'[0-9][a-zA-Z0-9.+:~-]{0,63}', version):
                return version
    raise SnapshotError('备份缺少完整的 Claude 安装记录。')


def pending(root):
    return root / '.harbor/rollback-pending'


def abort(root, stopped):
    transaction = checked(root, '.harbor/rollback-pending')
    current = checked(root, LAYER)
    marker = checked(root, MARKER)
    previous = checked(transaction, 'previous')
    saved_marker = checked(transaction, 'claude.updating')
    if not transaction.is_dir():
        raise SnapshotError('没有待撤销的切换。')
    stopped()
    if previous.is_dir():
        if current.exists():
            if (transaction / 'unused').exists():
                raise SnapshotError('切换状态异常，需人工核对。')
            current.rename(transaction / 'unused')
        previous.rename(current)
    if not current.is_dir():
        raise SnapshotError('找不到原应用层，保留现场。')
    if saved_marker.exists():
        if marker.exists():
            raise SnapshotError('更新标记冲突，需人工核对。')
        saved_marker.rename(marker)
    transaction.rename(transaction.with_name('aborted-' + uuid.uuid4().hex))


def apply(root, source, stopped):
    stopped()
    source, metadata = read_snapshot(root, source)
    if metadata.get('deployment') != fingerprint(root) or inspect_tree(source)[0] != metadata.get('sha256'):
        raise SnapshotError('备份内容、部署配置或交付版本不匹配。')
    if checked(source, MARKER).exists():
        raise SnapshotError('备份中有未完成的更新，不能用于回滚。')
    current = checked(root, LAYER)
    marker = checked(root, MARKER)
    candidate = checked(source, LAYER)
    if not current.is_dir() or not candidate.is_dir() or current.is_mount() or (marker.exists() and not marker.is_file()):
        raise SnapshotError('需要已有应用层、完整快照及普通更新记录。')
    transaction = pending(root)
    if transaction.exists() or transaction.is_symlink():
        raise SnapshotError('已有中断的切换，先核对并撤销。')
    with tempfile.TemporaryDirectory(dir=transaction.parent) as temp:
        stage = Path(temp) / 'stage'
        stage.mkdir(mode=0o700)
        names = (candidate.name,)
        digest, counts = inspect_tree(candidate.parent, stage, names)
        if inspect_tree(stage, names=names)[0] != digest or inspect_tree(source)[0] != metadata['sha256']:
            raise SnapshotError('复制期间备份或权限发生变化，已取消。')
        version = validate_layer(root, stage / candidate.name)
        if current.stat().st_dev != stage.stat().st_dev:
            raise SnapshotError('应用层与暂存区需要同一文件系统。')
        stopped()
        stage.rename(transaction)
    retained = transaction.with_name('before-rollback-' + uuid.uuid4().hex)
    try:
        current.rename(transaction / 'previous')
        (transaction / candidate.name).rename(current)
        if marker.exists():
            marker.rename(transaction / 'claude.updating')
        transaction.rename(retained)
    except (OSError, KeyboardInterrupt):
        if transaction.exists():
            abort(root, stopped)
        raise
    return {'version': version, 'retained': str(retained.relative_to(root)), **counts}
