import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import native_panel
import launch_result
import offline


class NativePanel(unittest.TestCase):
    def test_last_failure_survives_launcher_reconnect_until_next_accepted_request(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(subprocess, 'Popen') as launch:
            directory = Path(temp).resolve()
            panel = native_panel.Panel(self.folder, True, state=directory)
            launch.return_value.poll.return_value = launch_result.EXIT_CODES['package']
            self.assertEqual(panel.handle(b'chrome'), b'accepted')
            self.assertEqual(json.loads(panel.handle(b'status'))['failures'], {'chrome': 'package'})
            self.assertEqual((directory / 'last-failure-chrome').stat().st_mode & 0o777, 0o600)
            reconnect = native_panel.Panel(self.folder, True, state=directory)
            self.assertEqual(json.loads(reconnect.handle(b'status'))['failed'], ['chrome'])
            self.assertEqual(launch.call_count, 1)
            launch.return_value.poll.return_value = None
            self.assertEqual(reconnect.handle(b'chrome'), b'accepted')
            self.assertNotIn('failures', json.loads(reconnect.handle(b'status')))
            self.assertEqual(launch_result.read(directory), {})
            launch.return_value.poll.return_value = 0
            reconnect.refresh()
            self.assertEqual(launch_result.read(directory), {})

    def test_failure_state_drops_untrusted_data_and_never_follows_links(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            private = directory / 'private'
            private.write_text('private-host.example')
            path = directory / 'last-failure-claude'
            path.symlink_to(private)
            self.assertEqual(launch_result.read(directory), {})
            self.assertTrue(launch_result.record(directory, 'claude', 'cancelled'))
            self.assertEqual(private.read_text(), 'private-host.example')
            self.assertEqual(launch_result.read(directory), {'claude': 'cancelled'})
            for value in (b'private-host.example', b'cancelled\n', b'\xff', b'x' * 99):
                path.write_bytes(value)
                self.assertEqual(launch_result.read(directory), {})
            with self.assertRaises(ValueError):
                launch_result.record(directory, 'claude', private.read_text())
            with self.assertRaises(ValueError):
                launch_result.record(directory, '../other', 'unknown')
            directory.chmod(0o755)
            self.assertFalse(launch_result.record(directory, 'claude', 'process'))
            self.assertEqual(launch_result.read(directory), {})

    def test_launch_failure_codes_are_bounded(self):
        for reason, code in launch_result.EXIT_CODES.items():
            self.assertEqual(launch_result.classify(code), reason)
        for code in (-9, 1, 78, 255):
            self.assertEqual(launch_result.classify(code), 'unknown')
        with patch.object(subprocess, 'Popen', side_effect=OSError('private')):
            self.assertEqual(self.panel.handle(b'claude'), b'refused')
            self.assertEqual(json.loads(self.panel.handle(b'status'))['failures'], {'claude': 'launcher'})

    def setUp(self):
        self.folder = Path('/tmp/test bundle')
        self.panel = native_panel.Panel(self.folder, True)

    def test_fixed_launch_only_and_no_password_in_status(self):
        with patch.object(subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = None
            for value in (b'', b'claude\0', b'chrome --help', b'links', b'disconnect', b'install', b'claude\n', b'\xff'):
                self.assertEqual(self.panel.handle(value), b'refused')
            launch.assert_not_called()
            self.assertEqual(self.panel.handle(b'claude'), b'accepted')
            self.assertEqual(self.panel.handle(b'claude'), b'busy')
            launch.assert_called_once_with([sys.executable, str(ROOT / 'tools/native_session.py'), 'claude',
                                            '--offline', str(self.folder), '--persistent-profile'], cwd=ROOT,
                                           start_new_session=True, stdin=None)
            self.assertEqual(self.panel.handle(b'chrome'), b'accepted')
            self.assertEqual(launch.call_args.kwargs['stdin'], subprocess.DEVNULL)
            self.assertEqual(self.panel.handle(b'links'), b'refused')
            self.assertEqual(json.loads(self.panel.handle(b'status')), {
                'persistent': True, 'active': ['chrome', 'claude'], 'failed': [], 'links': 'disabled'})

    def test_password_reply_only_reaches_matching_claude_once(self):
        panel = native_panel.Panel(self.folder, True, mac_dialog=True)
        with patch.object(subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = None
            self.assertEqual(panel.handle(b'claude'), b'accepted')
            self.assertEqual(launch.call_args.kwargs['stdin'], subprocess.PIPE)
            identifier = launch.call_args.args[0][-1].encode()
            self.assertEqual(identifier, panel.pending)
            self.assertNotIn(identifier, panel.handle(b'status'))
            stream = launch.return_value.stdin.__enter__.return_value
            self.assertTrue(panel.launcher_message(b'wrong "invalid"\n'))
            stream.write.assert_not_called()
            reply = identifier + b' "synthetic"\n'
            self.assertEqual(panel.handle(reply), b'refused')
            self.assertTrue(panel.launcher_message(reply))
            self.assertTrue(panel.launcher_message(reply))
            stream.write.assert_called_once_with(b'"synthetic"\n')
            self.assertIsNone(panel.pending)
            panel.handle(b'chrome')
            self.assertNotIn('--dialog-id', launch.call_args.args[0])
            self.assertEqual(launch.call_args.kwargs['stdin'], subprocess.DEVNULL)
            with patch('builtins.print') as output:
                self.assertTrue(panel.launcher_message(b'stop\n'))
                output.assert_called_once_with('busy', flush=True)
            launch.return_value.poll.return_value = 0
            panel.refresh()
            self.assertFalse(panel.launcher_message(b'stop\n'))

    def test_failure_is_not_replayed_and_retry_is_bounded(self):
        panel = native_panel.Panel(self.folder, False)
        with patch.object(subprocess, 'Popen') as launch, patch.object(native_panel.time, 'monotonic', return_value=25) as clock:
            launch.return_value.poll.return_value = 1
            panel.handle(b'claude')
            self.assertEqual(launch.call_args.kwargs['stdin'], subprocess.DEVNULL)
            self.assertIn('--temporary-profile', launch.call_args.args[0])
            self.assertEqual(json.loads(panel.handle(b'status'))['failed'], ['claude'])
            self.assertEqual(panel.handle(b'claude'), b'busy')
            clock.return_value = 31
            panel.handle(b'status')
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(panel.handle(b'claude'), b'accepted')
            self.assertEqual(launch.call_count, 2)

    def test_link_start_and_stop_are_independent_of_app_processes(self):
        panel = native_panel.Panel(self.folder, False, allow_links=True)
        self.assertEqual(panel.handle(b'links'), b'refused')
        for app in ('chrome', 'claude'):
            panel.children[app] = Mock()
            panel.children[app].poll.return_value = None
        with patch.object(subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = None
            self.assertEqual(panel.handle(b'links'), b'accepted')
            self.assertEqual(launch.call_args.args[0], [sys.executable, str(ROOT / 'tools/native_links.py'), '--notify-ready'])
            self.assertEqual(launch.call_args.kwargs['stdout'], subprocess.PIPE)
            reader, writer = os.pipe()
            with os.fdopen(reader, 'rb') as stream, os.fdopen(writer, 'wb', buffering=0) as status:
                launch.return_value.stdout = stream
                self.assertEqual(json.loads(panel.handle(b'status'))['links'], 'connecting')
                self.assertEqual(panel.handle(b'links'), b'busy')
                status.write(b'\x01')
                self.assertEqual(json.loads(panel.handle(b'status'))['links'], 'active')
                self.assertEqual(panel.handle(b'disconnect'), b'accepted')
                launch.return_value.poll.return_value = 1
                self.assertEqual(json.loads(panel.handle(b'status'))['links'], 'failed')
                self.assertFalse(panel.links_ready)
            launch.return_value.send_signal.assert_called_once_with(signal.SIGINT)
            for app in ('chrome', 'claude'):
                panel.children[app].send_signal.assert_not_called()

    def test_panel_directory_rejects_symlinks_and_public_permissions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / '.harbor').mkdir()
            directory = offline.panel_directory(root)
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            directory.chmod(0o755)
            with self.assertRaises(ValueError):
                offline.panel_directory(root)
            directory.rmdir()
            directory.symlink_to(root)
            with self.assertRaises(ValueError):
                offline.panel_directory(root)
