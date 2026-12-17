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
        raise SnapshotError('The app folder or update record goes through a symlink; refusing to switch.')
    return path


def validate_layer(root, layer):
    expected = json.loads((root / 'apps.lock.json').read_text())['claude']['layer_digest']
    if checked(layer, 'SHALAYER').read_text().strip() != expected or (layer / 'DOWNLOADING').exists():
        raise SnapshotError('The Claude app layer in the snapshot does not match the pinned baseline, or its install is incomplete.')
    status = checked(layer, 'var/lib/dpkg/status').read_text()
    for paragraph in status.split('\n\n'):
        fields = dict(line.split(': ', 1) for line in paragraph.splitlines() if ': ' in line and not line.startswith(' '))
        if fields.get('Package') == 'claude-desktop' and fields.get('Status') == 'install ok installed':
            version = fields.get('Version', '')
            if re.fullmatch(r'[0-9][a-zA-Z0-9.+:~-]{0,63}', version):
                return version
    raise SnapshotError('The backup lacks a complete Claude install record.')


def pending(root):
    return root / '.harbor/rollback-pending'


def abort(root, stopped):
    transaction = checked(root, '.harbor/rollback-pending')
    current = checked(root, LAYER)
    marker = checked(root, MARKER)
    previous = checked(transaction, 'previous')
    saved_marker = checked(transaction, 'claude.updating')
    if not transaction.is_dir():
        raise SnapshotError('No switch to undo.')
    stopped()
    if previous.is_dir():
        if current.exists():
            if (transaction / 'unused').exists():
                raise SnapshotError('Unexpected switch state; needs a manual check.')
            current.rename(transaction / 'unused')
        previous.rename(current)
    if not current.is_dir():
        raise SnapshotError('Original app layer not found; leaving everything as it is.')
    if saved_marker.exists():
        if marker.exists():
            raise SnapshotError('Conflicting update markers; needs a manual check.')
        saved_marker.rename(marker)
    transaction.rename(transaction.with_name('aborted-' + uuid.uuid4().hex))


def apply(root, source, stopped):
    stopped()
    source, metadata = read_snapshot(root, source)
    if metadata.get('deployment') != fingerprint(root) or inspect_tree(source)[0] != metadata.get('sha256'):
        raise SnapshotError('Backup contents, deployment configuration or delivered version do not match.')
    if checked(source, MARKER).exists():
        raise SnapshotError('The backup contains an unfinished update and cannot be used for rollback.')
    current = checked(root, LAYER)
    marker = checked(root, MARKER)
    candidate = checked(source, LAYER)
    if not current.is_dir() or not candidate.is_dir() or current.is_mount() or (marker.exists() and not marker.is_file()):
        raise SnapshotError('Needs an existing app layer, a complete snapshot and a normal update record.')
    transaction = pending(root)
    if transaction.exists() or transaction.is_symlink():
        raise SnapshotError('An interrupted switch exists; check and undo it first.')
    with tempfile.TemporaryDirectory(dir=transaction.parent) as temp:
        stage = Path(temp) / 'stage'
        stage.mkdir(mode=0o700)
        names = (candidate.name,)
        digest, counts = inspect_tree(candidate.parent, stage, names)
        if inspect_tree(stage, names=names)[0] != digest or inspect_tree(source)[0] != metadata['sha256']:
            raise SnapshotError('The backup or permissions changed during copying; cancelled.')
        version = validate_layer(root, stage / candidate.name)
        if current.stat().st_dev != stage.stat().st_dev:
            raise SnapshotError('The app layer and staging area must be on the same filesystem.')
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
