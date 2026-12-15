import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import native_apps


class NativeApps(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.target = self.folder / 'apps'
        self.spec = dict(native_apps.package('chrome')[0], size=4, sha256=hashlib.sha256(b'good').hexdigest())
        self.archive = self.folder / self.spec['sha256']
        self.archive.write_bytes(b'good')
        self.header = b'\x7fELF\x02\x01' + bytes(12) + b'\xb7\x00'
        self.external = False
        for mocked in (patch.object(native_apps.os, 'geteuid', return_value=1000),
                       patch.object(native_apps.platform, 'system', return_value='Linux'),
                       patch.object(native_apps.platform, 'machine', return_value='aarch64'),
                       patch.object(native_apps, 'package', return_value=(self.spec, '')),
                       patch.object(native_apps.subprocess, 'check_output', side_effect=self.metadata),
                       patch.object(native_apps.subprocess, 'run', side_effect=self.extract)):
            mocked.start()
            self.addCleanup(mocked.stop)

    def metadata(self, command, **kwargs):
        self.assertEqual(command[:2], ['dpkg-deb', '-f'])
        return self.spec[command[-1].lower()]

    def extract(self, command, **kwargs):
        self.assertEqual(command[:2], ['dpkg-deb', '-x'])
        binary = command[-1] / 'opt/google/chrome/chrome'
        binary.parent.mkdir(parents=True)
        binary.write_bytes(self.header)
        binary.chmod(0o6755)
        if self.external:
            binary.with_name('external').symlink_to(self.archive)

    def stage(self):
        native_apps.stage_apps(self.folder, self.target, ['chrome'])

    def test_nonprivileged_output_and_no_replacement(self):
        self.stage()
        binary = self.target / 'chrome/chrome'
        self.assertEqual(binary.stat().st_mode & 0o7777, 0o755)
        with self.assertRaises(ValueError):
            self.stage()
        self.assertEqual(binary.read_bytes(), self.header)

    def test_tampering_rejected_before_extraction(self):
        self.archive.write_bytes(b'evil')
        with self.assertRaises(ValueError):
            self.stage()
        native_apps.subprocess.run.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [self.archive])

    def test_external_link_rejected(self):
        self.external = True
        with self.assertRaisesRegex(ValueError, 'symlink'):
            self.stage()
        self.assertFalse(self.target.exists())

    def test_wrong_machine_rejected(self):
        self.header = self.header[:18] + b'\x3e\x00'
        with self.assertRaisesRegex(ValueError, 'ARM64'):
            self.stage()
        self.assertFalse(self.target.exists())
