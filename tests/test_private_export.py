import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import private_check
import private_export
import snapshot


class PrivateExport(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.base / 'project'
        self.root.mkdir()
        (self.root / 'checksums.sha256').write_bytes(b'synthetic')
        self.expected = private_export.offline.digest(self.root / 'checksums.sha256')
        self.folder = self.base / 'destination'
        self.folder.mkdir(mode=0o700)
        self.state = self.base / 'state'
        self.state.mkdir(mode=0o700)

    def archive_file(self, data):
        path = self.folder / f'harbor-private-{hashlib.sha256(data).hexdigest()}.tar'
        path.write_bytes(data)
        path.chmod(0o600)
        return path

    def test_archive_keeps_snapshot_and_links_without_following(self):
        (self.root / 'checksums.sha256').write_bytes((ROOT / 'checksums.sha256').read_bytes())
        self.expected = private_export.offline.digest(self.root / 'checksums.sha256')
        (self.root / '.env').write_bytes(b'synthetic')
        (self.root / '.env').chmod(0o600)
        (self.root / 'webtop-data').mkdir()
        native = self.root / 'native-data'
        native.mkdir(mode=0o700)
        (native / 'sample').write_bytes(bytes(range(256)))
        os.link(native / 'sample', native / 'second')
        os.link(native / 'sample', self.root / 'webtop-data' / '桌面')
        (native / 'outside').symlink_to(self.base / 'missing')
        (native / 'link').symlink_to('sample')
        calls = []

        def run(command, **kwargs):
            action = command[1]
            calls.append(action)
            self.assertEqual(kwargs['cwd'], self.root)
            self.assertEqual(command[-2:], ['--experimental-arm64', '--json'])
            if action == 'backup':
                snapshot.backup(self.root, Path(command[2]), lambda: None)
            report = dict(command=action, ok=True, native_sessions=[], egress_change='none')
            return subprocess.CompletedProcess(command, 0, json.dumps(report))

        stream = io.BytesIO()
        with patch.object(subprocess, 'run', side_effect=run):
            checksum = private_export.export(self.root, self.expected, stream)
        self.assertEqual(checksum, hashlib.sha256(stream.getvalue()).hexdigest())
        self.assertEqual(calls, ['status', 'stop', 'backup'])
        self.assertFalse(list(self.base.glob('.export-*')))
        stream.seek(0)
        with tarfile.open(fileobj=stream) as archive:
            self.assertTrue(archive.getmember('snapshot/native-data/link').issym())
            self.assertTrue(archive.getmember('snapshot/native-data/second').islnk())
            self.assertEqual(archive.extractfile('snapshot/native-data/sample').read(), bytes(range(256)))
            metadata = json.load(archive.extractfile('snapshot/snapshot.json'))
            self.assertEqual(metadata['sha256'], snapshot.inspect_tree(self.root)[0])
            self.assertNotIn('snapshot/checksums.sha256', archive.getnames())
        path = self.archive_file(stream.getvalue())
        self.assertEqual(private_check.check(ROOT, path, native=True), 'layout')
        with patch.object(tarfile.TarFile, 'extractall', side_effect=AssertionError), \
                patch.object(tarfile.TarFile, 'extract', side_effect=AssertionError), patch.object(subprocess, 'run') as run:
            self.assertEqual(private_check.check(ROOT, path), 'verified')
            run.assert_not_called()
        for expected in ('verified', 'damaged'):
            result = subprocess.run([sys.executable, '-B', ROOT / 'tools/private_check.py', path],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, int(expected != 'verified'), result.stderr)
            self.assertEqual(result.stderr, '')
            self.assertEqual(json.loads(result.stdout), dict(schema=1, ok=expected == 'verified', backup_check=expected))
            path.write_bytes(b'broken')

    def test_native_layout_rejects_files_hidden_by_mounts(self):
        for name in ('webtop-data/projects/Downloads', 'native-data/projects/Downloads', 'native-data/downloads'):
            directory = self.root
            for part in Path(name).parts:
                directory /= part
                directory.mkdir(mode=0o700, exist_ok=True)
        (self.root / 'native-data/projects/example').write_text('fixture')
        for hidden in (None, 'webtop-data/projects', 'webtop-data/projects/Downloads', 'native-data/projects/Downloads'):
            if hidden:
                path = self.root / hidden / 'hidden'
                path.write_text('fixture')
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode='w') as archive:
                archive.add(self.root, arcname='snapshot')
            stream.seek(0)
            with tarfile.open(fileobj=stream) as archive:
                self.assertEqual(private_check.native_layout(archive), hidden is None)
            if hidden:
                path.unlink()

    def test_private_check_rejects_mismatched_and_malformed_snapshots(self):
        config = self.root / '.env'
        config.write_bytes(b'synthetic')
        config.chmod(0o600)
        data = self.root / 'webtop-data'
        data.mkdir()
        (data / 'sample').write_bytes(b'original-content')
        source = self.base / 'snapshot'
        snapshot.backup(self.root, source, lambda: None)
        for extra in (None, 'snapshot/.env', 'snapshot/../escape'):
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode='w') as archive:
                archive.add(source, arcname='snapshot')
                if extra:
                    archive.addfile(tarfile.TarInfo(extra))
            path = self.archive_file(stream.getvalue())
            self.assertEqual(private_check.check(ROOT, path), 'unconfirmed' if extra else 'version_mismatch')
            if not extra:
                altered = self.archive_file(stream.getvalue().replace(b'original-content', b'modified-content'))
                self.assertEqual(private_check.check(ROOT, altered), 'unconfirmed')
        alias = self.base / path.name
        alias.symlink_to(path)
        self.assertEqual(private_check.check(ROOT, alias), 'file')
        path.chmod(0o644)
        self.assertEqual(private_check.check(ROOT, path), 'file')

    def test_refuse_before_stop(self):
        with patch.object(subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                private_export.export(self.root, '0' * 64, io.BytesIO())
            run.assert_not_called()
            for phase, sessions in [('pending', []), ('none', ['harbor-native-chrome'])]:
                run.return_value.stdout = json.dumps(dict(command='status', ok=True, egress_change=phase,
                                                          native_sessions=sessions))
                with self.assertRaises(ValueError):
                    private_export.export(self.root, self.expected, io.BytesIO())
            self.assertEqual([call.args[0][1] for call in run.call_args_list], ['status', 'status'])

    def test_damaged_transfer_and_existing_backup(self):
        data = b'synthetic archive'
        checksum = hashlib.sha256(data).hexdigest()
        workspace = Mock()

        def transfer(command, stdout, stderr):
            self.assertNotIn(str(self.folder), command)
            self.assertEqual(stderr, subprocess.PIPE)
            stdout.write(payload)
            return subprocess.CompletedProcess(command, 0, stderr=('harbor-sha256:' + checksum + '\n').encode())

        workspace.guest.side_effect = transfer
        payload = data[:-1]
        with self.assertRaises(ValueError):
            private_export.receive(workspace, self.folder, self.state)
        self.assertFalse(list(self.folder.iterdir()))
        payload = data
        target = private_export.receive(workspace, self.folder, self.state)
        self.assertEqual(target.name, 'harbor-private-' + checksum + '.tar')
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            private_export.receive(workspace, self.folder, self.state)
        self.assertEqual(list(self.folder.iterdir()), [target])
        self.assertEqual(target.read_bytes(), data)

    def test_refuse_unsafe_destination_before_guest_call(self):
        workspace = Mock()
        (self.folder / '.git').mkdir()
        alias = self.base / 'alias'
        alias.symlink_to(self.base)
        for target in (self.folder, alias, self.state, ROOT, Path('relative')):
            with self.assertRaises(ValueError):
                private_export.receive(workspace, target, self.state)
        workspace.guest.assert_not_called()
