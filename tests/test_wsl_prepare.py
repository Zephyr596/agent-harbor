import configparser
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import windows_workspace as windows
import wsl_image
import wsl_prepare as prepare


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class WslPrepare(unittest.TestCase):
    def setUp(self):
        for target, name, value in ((prepare.platform, 'system', 'Windows'), (prepare.platform, 'machine', 'AMD64'),
                                    (prepare.probe_host, 'wsl_executable', ROOT / 'synthetic' / 'wsl.exe')):
            override = patch.object(target, name, return_value=value)
            override.start()
            self.addCleanup(override.stop)
        self.payload = gzip.compress(b'synthetic rootfs tar')
        pins = dict(IMAGE_BYTES=len(self.payload), IMAGE_SHA256=hashlib.sha256(self.payload).hexdigest())
        for name, value in pins.items():
            override = patch.object(prepare, name, value)
            override.start()
            self.addCleanup(override.stop)
        space = patch.object(prepare.shutil, 'disk_usage', return_value=Mock(free=prepare.MIN_FREE))
        space.start()
        self.addCleanup(space.stop)

    def opener(self, data=None):
        return Mock(side_effect=lambda url, timeout: Response(self.payload if data is None else data))

    def test_pins_are_fixed_https_and_consistent(self):
        self.assertTrue(prepare.IMAGE_URL.startswith('https://cloud-images.ubuntu.com/wsl/releases/24.04/2'))
        self.assertTrue(prepare.IMAGE_URL.endswith('/' + prepare.IMAGE_NAME))
        self.assertNotIn('current', prepare.IMAGE_URL)
        self.assertEqual(prepare.DISTRO, windows.DISTRO)
        self.assertRegex(prepare.SNAPSHOT, r'^\d{8}T\d{6}Z$')
        self.assertIn('APT::Snapshot=' + prepare.SNAPSHOT, prepare.PROVISION)
        self.assertEqual(prepare.PROVISION.count('APT::Snapshot='), 2)

    def test_wsl_conf_satisfies_existing_image_policy(self):
        files = {'etc/wsl.conf': prepare.WSL_CONF,
                 'etc/passwd': f'{prepare.USER}:x:1000:1000::/home/{prepare.USER}:/bin/bash\n',
                 'usr/lib/os-release': 'ID=ubuntu\nVERSION_ID="24.04"\n'}
        wsl_image.check_settings(files)
        self.assertIn(prepare.WSL_CONF, prepare.PROVISION)

    def test_provision_is_least_privilege(self):
        script = prepare.PROVISION
        self.assertNotIn('sudo', script)
        self.assertNotIn('NOPASSWD', script)
        self.assertNotIn('--privileged', script)
        self.assertIn('--groups docker ' + prepare.USER, script)
        self.assertIn('passwd --lock ' + prepare.USER, script)
        self.assertIn('exec >/var/log/agent-harbor-provision.log', script)

    def test_requires_windows_and_wsl(self):
        with patch.object(prepare.platform, 'system', return_value='Darwin'):
            self.assertEqual(prepare.prepare_guest(Path('/tmp'))['error'], 'requires_windows_x64')
        with patch.object(prepare.probe_host, 'wsl_executable', return_value=None):
            self.assertEqual(prepare.prepare_guest(Path('/tmp'))['error'], 'wsl_missing')

    def test_existing_distro_or_directory_untouched(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(prepare, 'wsl') as wsl:
            folder = Path(temp).resolve()
            wsl.return_value = ('Ubuntu\r\n' + prepare.DISTRO.lower() + '\r\n').encode('utf-16-le')
            opener = self.opener()
            report = prepare.prepare_guest(folder, opener)
            self.assertEqual(report['error'], 'distro_exists')
            self.assertFalse(report['attempted'])
            opener.assert_not_called()
            self.assertEqual(wsl.call_count, 1)
            (folder / prepare.DISTRO).mkdir()
            self.assertEqual(prepare.prepare_guest(folder, opener)['error'], 'import_directory')
            self.assertEqual(wsl.call_count, 1)

    def test_space_checked_before_download(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(prepare, 'wsl', return_value=b''), \
                patch.object(prepare.shutil, 'disk_usage', return_value=Mock(free=prepare.MIN_FREE - 1)):
            opener = self.opener()
            self.assertEqual(prepare.prepare_guest(Path(temp).resolve(), opener)['error'], 'import_space')
            opener.assert_not_called()

    def test_tampered_download_discarded_before_import(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(prepare, 'wsl', return_value=b'') as wsl:
            folder = Path(temp).resolve()
            tampered = bytearray(self.payload)
            tampered[-1] ^= 1
            report = prepare.prepare_guest(folder, self.opener(bytes(tampered)))
            self.assertEqual(report['error'], 'image_unconfirmed')
            self.assertFalse(report['attempted'])
            self.assertEqual(list(folder.iterdir()), [])
            self.assertEqual(wsl.call_count, 1)
            report = prepare.prepare_guest(folder, self.opener(self.payload + b'extra'))
            self.assertEqual(report['error'], 'image_unconfirmed')
            self.assertEqual(list(folder.iterdir()), [])

    def test_existing_image_reverified(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(prepare, 'wsl', return_value=b''):
            folder = Path(temp).resolve()
            (folder / prepare.IMAGE_NAME).write_bytes(b'stale')
            opener = self.opener()
            self.assertEqual(prepare.prepare_guest(folder, opener)['error'], 'image_unconfirmed')
            opener.assert_not_called()

    def test_import_provision_terminate_in_order(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(prepare, 'wsl') as wsl:
            folder = Path(temp).resolve()
            imported = {}

            def fake(executable, *arguments, source=b'', timeout=60):
                if arguments[0] == '--import':
                    imported['tar'] = Path(arguments[3]).read_bytes()
                    imported['done'] = True
                if arguments[:2] == ('--list', '--quiet'):
                    return ('Ubuntu\r\n' + (prepare.DISTRO if imported else '')).encode('utf-16-le')
                return b''

            wsl.side_effect = fake
            report = prepare.prepare_guest(folder, self.opener())
            self.assertTrue(report['ok'], report)
            self.assertTrue(report['registered'] and report['provisioned'])
            self.assertEqual(report['next'], 'status')
            self.assertNotIn('Ubuntu', json.dumps(report))
            self.assertEqual(imported['tar'], b'synthetic rootfs tar')
            calls = [call.args[1:] for call in wsl.call_args_list]
            self.assertEqual(calls[1][:3], ('--import', prepare.DISTRO, str(folder / prepare.DISTRO)))
            self.assertEqual(calls[1][-2:], ('--version', '2'))
            self.assertEqual(calls[3][:4], ('--distribution', prepare.DISTRO, '--user', 'root'))
            self.assertEqual(wsl.call_args_list[3].kwargs['source'], prepare.PROVISION.encode())
            self.assertEqual(calls[4], ('--terminate', prepare.DISTRO))
            self.assertTrue((folder / prepare.IMAGE_NAME).is_file())
            self.assertEqual(sorted(path.name for path in folder.iterdir()), sorted([prepare.DISTRO, prepare.IMAGE_NAME]))

    def test_provision_failure_reported_without_unregister(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(prepare, 'wsl') as wsl:
            folder = Path(temp).resolve()
            state = {}

            def fake(executable, *arguments, source=b'', timeout=60):
                if arguments[0] == '--import':
                    state['imported'] = True
                if arguments[0] == '--distribution':
                    raise subprocess.CalledProcessError(1, 'wsl')
                if arguments[:2] == ('--list', '--quiet'):
                    return prepare.DISTRO.encode() if state else b''
                return b''

            wsl.side_effect = fake
            report = prepare.prepare_guest(folder, self.opener())
            self.assertEqual(report['error'], 'provision_failed')
            self.assertTrue(report['registered'])
            self.assertFalse(report['provisioned'])
            self.assertFalse(any('--unregister' in call.args for call in wsl.call_args_list))

    def test_cli_requires_folder_and_consent(self):
        for argv in (['prepare-guest', '--confirm'], ['prepare-guest', '--folder', 'D:\\x']):
            with patch.object(sys, 'argv', ['windows_workspace.py', *argv]), patch.object(sys, 'stderr'), \
                    patch.object(prepare, 'prepare_guest') as run, self.assertRaises(SystemExit):
                windows.main()
            run.assert_not_called()

    def test_dashboard_messages(self):
        import runpy
        dashboard = runpy.run_path(str(ROOT / 'tools/windows_dashboard.pyw'))
        summary = dashboard['summary']
        self.assertIn('created and configured', summary(dict(ok=True, registered=True, provisioned=True)))
        for error in ('distro_exists', 'import_space', 'image_unconfirmed', 'provision_failed', 'import_directory'):
            self.assertIn(error, dashboard['ERRORS'])
            self.assertNotEqual(summary({'error': error}), 'The operation did not finish.')


if __name__ == '__main__':
    unittest.main()
