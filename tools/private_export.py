"""Stream a verified, stopped workspace snapshot out of the dedicated Linux guest."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

import harbor
import offline


class ArchiveWriter:
    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()

    def write(self, data):
        if self.stream.write(data) != len(data):
            raise OSError('Incomplete archive transfer')
        self.digest.update(data)
        return len(data)


def export(root, expected, stream):
    if offline.digest(root / 'checksums.sha256') != expected:
        raise ValueError('Version mismatch')

    def run(action, *args):
        result = subprocess.run(['./harbor', action, *args, '--experimental-arm64', '--json'], cwd=root,
                                stdin=subprocess.DEVNULL, capture_output=True, check=True)
        report = json.loads(result.stdout)
        if report.get('command') != action or report.get('ok') is not True:
            raise ValueError('Unconfirmed workspace operation')
        return report

    status = run('status')
    if status.get('egress_change') not in ('none', 'previous') or status.get('native_sessions') != []:
        raise ValueError('Workspace not idle')
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.export-') as directory:
        snapshot = Path(directory) / 'snapshot'
        run('stop')
        run('backup', str(snapshot))
        writer = ArchiveWriter(stream)
        with tarfile.open(fileobj=writer, mode='w|', dereference=False) as archive:
            archive.add(snapshot, arcname='snapshot')
        stream.flush()
        return writer.digest.hexdigest()


def receive(workspace, folder, state):
    if (not folder.is_absolute() or folder.resolve() != folder or not folder.is_dir()
            or folder.is_relative_to(harbor.ROOT) or folder.is_relative_to(state)
            or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o022
            or any((parent / '.git').exists() for parent in (folder, *folder.parents))):
        raise ValueError('Choose a private local directory outside the repository')
    expected = offline.digest(harbor.ROOT / 'checksums.sha256')
    command = 'cd "$HOME/harbor-local/project" && exec python3 -B tools/private_export.py ' + expected
    with tempfile.TemporaryDirectory(dir=folder, prefix='.harbor-export-') as directory:
        stage = Path(directory) / 'private.tar'
        with os.fdopen(os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as output:
            result = workspace.guest(command, stdout=output, stderr=subprocess.PIPE)
            os.fsync(output.fileno())
        match = re.search(rb'(?:^|\n)harbor-sha256:([0-9a-f]{64})\n\Z', result.stderr)
        if not match or not stage.stat().st_size or offline.digest(stage) != match[1].decode():
            raise ValueError('Incomplete private transfer')
        target = folder / ('harbor-private-' + match[1].decode() + '.tar')
        os.link(stage, target)
        return target


if __name__ == '__main__':
    if sys.stdout.isatty() or len(sys.argv) != 2 or not re.fullmatch('[a-f0-9]{64}', sys.argv[1]):
        raise SystemExit(1)
    os.umask(0o077)
    checksum = export(harbor.ROOT, sys.argv[1], sys.stdout.buffer)
    print('harbor-sha256:' + checksum, file=sys.stderr, flush=True)
