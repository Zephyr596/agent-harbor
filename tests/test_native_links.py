import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import native_links
import native_open
import native_session

LOGIN = 'https://claude.ai/login?test=a%26b&other=$(false)#fragment'
CALLBACK = 'claude://claude.ai/oauth/callback?test=a%3Db&other=two'


class NativeLinks(unittest.TestCase):
    def test_desktop_defaults_have_one_literal_url_slot(self):
        for app, scheme in [('chrome', 'claude'), ('claude', 'https')]:
            files = native_session.link_files(app)
            desktop = files['/usr/share/applications/harbor-link.desktop'].read_text().splitlines()
            defaults = files['/etc/xdg/mimeapps.list'].read_text().splitlines()
            self.assertIn('Exec=/usr/bin/xdg-open %u', desktop)
            self.assertIn('MimeType=x-scheme-handler/' + scheme + ';', desktop)
            self.assertEqual(defaults, ['[Default Applications]', 'x-scheme-handler/' + scheme + '=harbor-link.desktop;'])
            self.assertTrue(files['/usr/bin/xdg-open'].stat().st_mode & 0o111)

    def test_bridge_uses_only_bound_ids_and_private_stdio(self):
        ids = {'chrome': 'a' * 64, 'claude': 'b' * 64}
        with patch.object(subprocess, 'Popen') as popen, patch.object(native_links, 'wait_ready') as ready:
            popen.return_value.returncode = 0
            self.assertTrue(native_links.connect(ids))
            self.assertEqual(popen.call_count, 2)
            ready.assert_called_once()
            for app, call in zip(ids, popen.call_args_list):
                self.assertEqual(call.args[0][-6:], ['exec', '-i', ids[app], '/usr/bin/xdg-open', '--relay', app])
                self.assertIs(call.kwargs['stdin'], call.kwargs['stdout'])
                self.assertEqual(call.kwargs['stderr'], subprocess.PIPE)
                self.assertEqual(call.kwargs['stdin'].fileno(), -1)

    def test_handshake_requires_two_distinct_live_peers(self):
        with ExitStack() as stack:
            chrome, claude = socket.socketpair()
            helpers = []
            for app, channel in [('chrome', chrome), ('claude', claude)]:
                stack.enter_context(channel)
                command = [sys.executable, '-B', '-c',
                           'import native_open,sys; native_open.handshake(sys.argv[1],0,1,2); sys.stdin.buffer.read(1)', app]
                helpers.append(stack.enter_context(subprocess.Popen(command, cwd=ROOT / 'tools', stdin=channel,
                                                                    stdout=channel, stderr=subprocess.PIPE)))
            try:
                native_links.wait_ready(helpers)
            finally:
                chrome.shutdown(socket.SHUT_RDWR)
            for helper in helpers:
                self.assertEqual(helper.wait(timeout=3), 0)
        with patch.object(native_open.os, 'write') as write, \
                patch.object(native_open.select, 'select', return_value=([0], [], [])), \
                patch.object(native_open.os, 'read', return_value=b'C'):
            with self.assertRaises(ValueError):
                native_open.handshake('chrome', 0, 1, 2)
            write.assert_called_once_with(1, b'C')

    def test_refuse_wrong_targets_and_arguments(self):
        with patch.object(subprocess, 'run') as run:
            for link in ['--help', 'https://claude.ai.evil.invalid/', 'https://claude.ai@evil.invalid/',
                         'https://claude.ai:443/', 'https://[::1]/', 'https://[', LOGIN + '\n', LOGIN + '\0',
                         'https://claude.ai/\\evil', 'https://claude.ai//evil', 'http://claude.ai/',
                         'file:///config', 'claude://claude.ai/new', 'claude://code/oauth/callback',
                         'claude://claude.ai/oauth/callback/../new', LOGIN + 'a' * 8192]:
                for target in native_open.TARGETS:
                    self.assertFalse(native_open.deliver(target, link.encode()), link[:50])
            run.assert_not_called()

    def test_bidirectional_literal_arguments_and_shutdown(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            chrome, claude = socket.socketpair()
            relays = []
            endpoints = {}
            for app, channel in [('chrome', chrome), ('claude', claude)]:
                stack.enter_context(channel)
                listener = stack.enter_context(socket.socket(socket.AF_UNIX))
                endpoints[app] = str(Path(temp) / app)
                listener.bind(endpoints[app])
                listener.listen(2)
                thread = threading.Thread(target=native_open.relay, daemon=True,
                                          args=(app, listener, channel.fileno(), channel.fileno()))
                thread.start()
                relays.append(thread)
            with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
                for app, target, url, wrong in [('claude', 'chrome', LOGIN, CALLBACK), ('chrome', 'claude', CALLBACK, LOGIN)]:
                    with patch.object(native_open, 'ENDPOINT', endpoints[app]):
                        self.assertFalse(native_open.request(wrong))
                        self.assertTrue(native_open.request(url))
                    arguments = run.call_args.args[0]
                    self.assertEqual(arguments[0], '/' + native_session.native_apps.APPS[target][2])
                    self.assertEqual(arguments[1:], ['--ozone-platform=x11', '--proxy-server=' + native_session.PROXY, url])
                    self.assertFalse(run.call_args.kwargs.get('shell'))
                    self.assertEqual(run.call_args.kwargs['stdout'], subprocess.DEVNULL)
                    self.assertEqual(run.call_args.kwargs['stderr'], subprocess.DEVNULL)
                self.assertEqual(run.call_count, 2)
                run.return_value.returncode = 1
                with patch.object(native_open, 'ENDPOINT', endpoints['chrome']):
                    self.assertFalse(native_open.request(CALLBACK))
            chrome.shutdown(socket.SHUT_RDWR)
            for thread in relays:
                thread.join(2)
                self.assertFalse(thread.is_alive())

    def test_not_ready_and_replaced_sessions_fail_closed(self):
        identity = 'a' * 64
        with patch.object(native_links.harbor, 'docker', return_value=subprocess.CompletedProcess([], 0, identity)), \
                patch.object(native_session, 'check_session', return_value={'passed': False, 'first_run': True}) as check:
            with self.assertRaises(ValueError):
                native_links.verified_ids()
            check.assert_called_once_with('chrome', expected_id=identity)
        with patch.object(native_session, 'workspace', return_value=('firewall', 'image')), \
                patch.object(native_links.harbor, 'docker', return_value=subprocess.CompletedProcess([], 0, '[{"Id":"other"}]')) as docker:
            self.assertEqual(native_session.check_session('chrome', identity)['error'], 'session_changed')
            docker.assert_called_once_with('inspect', 'harbor-native-chrome')
