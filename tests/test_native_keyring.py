import getpass
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import native_apps
import native_keyring
import native_session


class NativeKeyring(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.login = self.home / '.local/share/keyrings/login.keyring'

    def prompt(self, answers, terminal=True):
        with patch.object(sys.stdin, 'isatty', return_value=terminal), patch.object(getpass, 'getpass', side_effect=answers):
            return native_session.keyring_password(self.home)

    def test_secure_prompt_and_confirmation(self):
        self.assertEqual(self.prompt(['test-only', 'test-only']), b'test-only')
        with self.assertRaises(ValueError):
            self.prompt([], False)
        for answers in [[''], ['  '], ['abc\0def'], ['a\nb'], ['x' * 1025], ['test-only', 'different']]:
            with self.assertRaises(ValueError):
                self.prompt(answers)

    def test_private_dialog_pipe_and_cancellation(self):
        identifier = 'a' * 32
        for value in ['示例', None, '', '  ', 'x' * 1025, 'a\nb', ['wrong']]:
            pipe = io.TextIOWrapper(io.BytesIO(json.dumps(value).encode() + b'\n'))
            with patch.object(sys, 'stdin', pipe), patch.object(sys, 'stdout', io.StringIO()) as output, \
                    patch.object(getpass, 'getpass') as terminal:
                if value == '示例':
                    self.assertEqual(native_session.keyring_password(self.home, identifier), value.encode())
                else:
                    with self.assertRaises(ValueError):
                        native_session.keyring_password(self.home, identifier)
                self.assertEqual(output.getvalue(), 'create ' + identifier + '\n')
                terminal.assert_not_called()
            pipe.close()

    def test_old_profile_never_silently_reinitialized(self):
        self.login.parent.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.prompt([])
        self.login.write_bytes(b'plain')
        self.login.chmod(0o600)
        with self.assertRaises(ValueError):
            self.prompt([])
        self.login.write_bytes(b'GnomeKeyring\n\r\0\n')
        self.assertEqual(self.prompt(['unlock']), b'unlock')
        self.login.chmod(0o644)
        with self.assertRaises(ValueError):
            self.prompt([])
        self.login.unlink()
        self.login.symlink_to(self.home / 'other')
        with self.assertRaises(ValueError):
            self.prompt([])

    def test_lock_property_instead_of_daemon_exit_code(self):
        for code, response, ready in [(0, b'(<true>,)', False), (0, b'', False), (1, b'(<false>,)', False),
                                      (0, b'(<false>,)\n', True)]:
            with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], code, response)):
                self.assertEqual(native_keyring.unlocked(), ready)

    def test_password_passed_to_daemon_only_on_stdin(self):
        with patch.object(native_keyring, 'RUNTIME', str(self.home / 'runtime')), \
                patch.object(native_keyring, 'unlocked', return_value=False), \
                patch.object(native_keyring.time, 'sleep'), patch.object(subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                native_keyring.start(b'')
            run.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'locked'):
                native_keyring.start(b'test-only')
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.kwargs['input'], b'test-only')
            for call in run.call_args_list:
                self.assertNotIn('test-only', str(call.args))
                self.assertNotIn('env', call.kwargs)

    def test_persistent_claude_requires_private_keyring(self):
        with patch.object(native_session, 'ROOT', self.home):
            native_session.offline.project_mounts(self.home, create=True)
            with self.assertRaises(ValueError):
                native_session.command('claude', self.home, 'id', 'image', persistent=True)
            args = native_session.command('claude', self.home, 'id', 'image', persistent=True, secrets=self.home / 'ring')
        self.assertIn('-i', args)
        self.assertIn(native_keyring.STORE, args)
        for name, target in [('projects', '/config/projects'), ('downloads', '/config/projects/Downloads')]:
            self.assertIn(f'type=bind,src={self.home}/native-data/{name},dst={target},bind-recursive=disabled', args)
        self.assertIn('DBUS_SESSION_BUS_ADDRESS=' + native_keyring.BUS, args)
        self.assertNotIn('--password-store=basic', args)
        self.assertNotIn('docker.sock', ' '.join(args))
        self.assertTrue(any(item.endswith('dst=/etc/passwd,readonly') for item in args))

    def test_offline_dependencies_are_verified_prior_to_extraction(self):
        spec, url = next(native_apps.keyring_packages())
        self.assertTrue(url.startswith('https://ports.ubuntu.com/ubuntu-ports/pool/'))
        (self.home / spec['sha256']).write_bytes(b'X' * spec['size'])
        with patch.object(subprocess, 'check_output') as metadata, self.assertRaises(ValueError):
            native_apps.unpack_keyring(self.home, self.home)
        metadata.assert_not_called()
