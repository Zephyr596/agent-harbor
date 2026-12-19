import base64
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import runpy
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import windows_workspace as windows
import desktop_viewer as viewer
import wsl_desktop
import wsl_guest_probe as guest


class WindowsWorkspace(unittest.TestCase):
    def setUp(self):
        for target, name, value in ((windows.platform, 'system', 'Windows'), (windows.platform, 'machine', 'AMD64'),
                                    (windows.probe_host, 'wsl_executable', ROOT / 'synthetic' / 'wsl.exe')):
            override = patch.object(target, name, return_value=value)
            override.start()
            self.addCleanup(override.stop)
        self.inventory = ('private-name\r\n' + windows.DISTRO + '\r\n').encode('utf-16-le')
        self.running = windows.DISTRO.encode('utf-8')
        self.checks = dict.fromkeys(windows.CHECKS, True)
        self.settings = dict(EGRESS_SERVER_IP='192.0.2.2', EGRESS_SERVER_PORT='28443', SS_PASSWORD='AQEBAQEBAQEBAQEBAQEBAQ==',
                             DNS_UPSTREAM_IP='192.0.2.3', DNS_UPSTREAM_PORT='53', SANDBOX_TZ='Etc/UTC', EXPECTED_EGRESS_IP='')

    def test_direct_settings_and_legacy_profile_identity(self):
        direct = self.settings | {'EGRESS_MODE': 'direct', 'EGRESS_SERVER_IP': '', 'SS_PASSWORD': ''}
        guest.validate_proxy(direct)
        for change in ({'EGRESS_SERVER_IP': '192.0.2.2'}, {'SS_PASSWORD': 'AQEBAQEBAQEBAQEBAQEBAQ=='},
                       {'EGRESS_MODE': 'socks5'}, {'DNS_UPSTREAM_IP': ''}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                guest.validate_proxy(direct | change)
        explicit = self.settings | {'EGRESS_MODE': 'shadowsocks'}
        guest.validate_proxy(explicit)
        self.assertEqual(guest.profile_digest('a' * 64, explicit), guest.profile_digest('a' * 64, self.settings))
        self.assertNotEqual(guest.profile_digest('a' * 64, direct), guest.profile_digest('a' * 64, self.settings))

    def test_connected_configuration_is_strict_and_validated_before_wsl(self):
        guest.validate_proxy(self.settings)
        with patch.object(windows, 'inspect_windows') as inspect:
            for change in ({'WEBTOP_IMAGE': 'other'}, {'SS_PASSWORD': 'short'}, {'EGRESS_SERVER_IP': '127.0.0.1'},
                           {'DNS_UPSTREAM_IP': '::1'}, {'EGRESS_SERVER_PORT': '53'}, {'DNS_UPSTREAM_PORT': '65536'},
                           {'EXPECTED_EGRESS_IP': 'host'}, {'SANDBOX_TZ': '../bad'}, {'SANDBOX_TZ': 'UTC\nUID=0'}):
                with self.assertRaises(ValueError):
                    windows.workspace_session('directory', 'create', Mock(), settings=self.settings | change)
            inspect.assert_not_called()

    def test_connected_session_sends_configuration_only_after_guest_ready(self):
        with patch.object(windows, 'inspect_windows', return_value={'next': 'manual_validation', 'deployment': False}), \
                patch.object(windows, 'query', return_value=self.running), patch.object(subprocess, 'Popen') as launch, \
                patch.object(windows, 'transfer', side_effect=lambda *args: dict(files=2, bytes=12)), \
                patch.object(windows.bundle_check, 'verified_files') as files, patch.object(windows, 'check_desktop'):
            process = launch.return_value.__enter__.return_value
            process.wait.return_value = 0
            process.stdout.readline.return_value = b'other\n'
            stream = process.stdin.__enter__.return_value
            with self.assertRaises(ValueError):
                windows.workspace_session('directory', 'create', Mock(), settings=self.settings)
            self.assertNotIn(self.settings['SS_PASSWORD'], str(stream.write.call_args_list))
            process.stdout.readline.side_effect = itertools.cycle([b'transfer-ready\n', b'proxy-ready\n', b'images\n',
                                                                   b'isolation\n', b'chrome\n', b'egress\n', b'window\n', b'https\n'])
            for mode, bundle in (('create', 'chrome'), ('resume', 'base')):
                receipt = dict(files=2, bytes=12, workspace=mode, stopped=True, retained=True, chrome='window', egress=True)
                process.stdout.read.return_value = json.dumps(receipt).encode()
                stages = []
                report = windows.workspace_session('directory', mode, Mock(), settings=self.settings, progress=stages.append)
                self.assertEqual(stages[-8:], ['images', 'isolation', 'chrome', 'egress', 'window', 'https', 'running', 'stop'])
                files.assert_called_with('directory', 'amd64', bundle)
                self.assertEqual(launch.call_args.args[0][-2], '--connected-' + mode)
                self.assertNotIn(self.settings['SS_PASSWORD'], str(launch.call_args))
                self.assertEqual(json.loads(stream.write.call_args_list[-2].args[0]), self.settings)
                self.assertEqual(report['session'], receipt)
                self.assertNotIn(self.settings['SS_PASSWORD'], json.dumps(report))
                for change in ({'chrome': 'logged_in'}, {'egress': 1}, {'egress': False}, {'stopped': False}):
                    process.stdout.read.return_value = json.dumps(receipt | change).encode()
                    with self.assertRaises(ValueError):
                        windows.workspace_session('directory', mode, Mock(), settings=self.settings)

    def test_refused_session_transmits_only_nonsecret_identity(self):
        with patch.object(windows, 'inspect_windows', return_value={'next': 'manual_validation', 'deployment': False}), \
                patch.object(windows, 'query', return_value=self.running), patch.object(subprocess, 'Popen') as launch, \
                patch.object(windows, 'transfer') as transfer, patch.object(windows.bundle_check, 'verified_files'):
            process = launch.return_value.__enter__.return_value
            stream = process.stdin.__enter__.return_value
            for code in windows.PREFLIGHT_ERRORS:
                stream.reset_mock()
                process.stdout.readline.return_value = code.encode() + b'\n'
                report = windows.workspace_session('directory', 'resume', Mock(), settings=self.settings)
                self.assertFalse(report['ok'])
                self.assertEqual(report['error'], code)
                self.assertEqual(stream.write.call_count, 1)
                self.assertRegex(stream.write.call_args.args[0], rb'^[0-9a-f]{64}\n$')
            transfer.assert_not_called()
            process.stdout.readline.return_value = b'private-error\n'
            with self.assertRaises(windows.SessionFailure) as failure:
                windows.workspace_session('directory', 'create', Mock(), settings=self.settings)
            self.assertEqual(failure.exception.stage, 'preflight')
            self.assertNotIn('private-error', str(failure.exception))
            transfer.assert_not_called()

    def test_unexpected_egress_event_stops_without_displaying_raw_data(self):
        with patch.object(windows, 'inspect_windows', return_value={'next': 'manual_validation', 'deployment': False}), \
                patch.object(windows, 'query', return_value=self.running), patch.object(subprocess, 'Popen') as launch, \
                patch.object(windows, 'transfer', return_value={}), patch.object(windows.bundle_check, 'verified_files'), \
                patch.object(windows, 'check_desktop') as check:
            process = launch.return_value.__enter__.return_value
            process.stdout.readline.side_effect = [b'transfer-ready\n', b'proxy-ready\n', b'images\n', b'isolation\n',
                                                   b'chrome\n', b'egress\n', b'private-error\n']
            with self.assertRaises(windows.SessionFailure) as failure:
                windows.workspace_session('directory', 'resume', Mock(), settings=self.settings)
            self.assertEqual(failure.exception.stage, 'egress')
            check.assert_not_called()
            dashboard = runpy.run_path(str(ROOT / 'tools/windows_dashboard.pyw'))
            message = dashboard['summary']({'error': 'session_unconfirmed', 'stage': failure.exception.stage})
            self.assertIn('DNS', message)
            self.assertNotIn('private-error', message)
            self.assertNotIn('private-error', dashboard['summary']({'error': 'session_unconfirmed', 'stage': 'private-error'}))

    def test_recovery_requires_consent_and_filters_guest_data(self):
        dashboard = runpy.run_path(str(ROOT / 'tools/windows_dashboard.pyw'))
        with patch.object(windows, 'query') as query, patch.object(sys, 'stderr', io.StringIO()), \
                patch.object(sys, 'argv', ['tool', 'recovery']), self.assertRaises(SystemExit):
            windows.main()
        query.assert_not_called()
        checks = self.checks | dict.fromkeys(windows.ENGINE_CHECKS, True)
        states = dict(offline='transfer-ready', connected='profile_exists')
        with patch.object(windows, 'query') as query:
            for payload in (states, states | {'offline': 'profile_unconfirmed'}, states | {'extra': 'private'},
                            states | {'connected': 'private'}):
                query.side_effect = [self.inventory, self.running, json.dumps(checks), self.running, json.dumps(payload)]
                report = windows.recovery_check()
                self.assertEqual(query.call_args.args[-2], '--recovery')
                self.assertEqual(report['next'], 'stop')
                self.assertEqual(report['ok'], payload == states)
                self.assertNotIn('private', json.dumps(report))
                if payload == states:
                    self.assertEqual(report['recovery'], dict(offline='missing', connected='identity_present'))
                    self.assertIn('original version and egress settings', dashboard['summary'](report))
                elif 'private' in payload.values():
                    self.assertEqual(report['error'], 'recovery_unconfirmed')
                else:
                    self.assertIn('do not overwrite', dashboard['summary'](report))

    @unittest.skipIf(sys.platform == 'win32', 'Guest locking requires Unix')
    def test_recovery_inspects_without_repair_and_respects_lock(self):
        import fcntl
        with tempfile.TemporaryDirectory() as temp, patch.object(guest, 'workspace_home') as home, \
                patch.object(guest, 'empty_engine', return_value=True), patch.object(sys, 'stdout', io.StringIO()) as output:
            parent = Path(temp).resolve()
            home.return_value = parent
            digest = 'a' * 64
            profile = parent / '.agent-harbor-connected'
            profile.mkdir(mode=0o700)
            (profile / 'webtop-data/.config').mkdir(parents=True)
            marker = profile / 'identity.json'
            def inspect():
                return guest.workspace_session(None, parent, digest, 'recovery')
            self.assertEqual(inspect(), dict(offline='transfer-ready', connected='profile_unconfirmed'))
            self.assertFalse(marker.exists())
            marker.write_bytes(json.dumps(guest.profile_identity(profile, 'b' * 64, 'amd64')).encode())
            marker.chmod(0o600)
            self.assertEqual(inspect()['connected'], 'profile_exists')
            profile.rename(parent / '.agent-harbor-lab')
            self.assertEqual(inspect()['offline'], 'profile_unconfirmed')
            profile.symlink_to(parent / '.agent-harbor-lab', target_is_directory=True)
            self.assertEqual(inspect()['connected'], 'profile_unsafe')
            descriptor = os.open(parent, os.O_RDONLY)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(ValueError):
                    inspect()
                with self.assertRaises(ValueError):
                    guest.workspace_session(None, parent, digest, 'create')
                self.assertEqual(output.getvalue(), 'session_busy\n')
            finally:
                os.close(descriptor)
            self.assertEqual(inspect()['connected'], 'profile_unsafe')

    def test_guest_preflight_rejects_nonempty_engine_and_busy_port(self):
        with patch.object(guest, 'empty_engine', return_value=False) as empty, patch.object(guest.socket, 'socket') as socket_factory:
            self.assertEqual(guest.session_preflight(ROOT, 'create', 'test', 'amd64'), 'engine_not_empty')
            socket_factory.assert_not_called()
            empty.return_value = True
            listener = socket_factory.return_value.__enter__.return_value
            listener.bind.side_effect = OSError()
            self.assertEqual(guest.session_preflight(ROOT, 'create', 'test', 'amd64'), 'port_unavailable')
            listener.bind.assert_called_once_with(('127.0.0.1', 3001))
            listener.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind.side_effect = None
            listener.listen.side_effect = OSError()
            self.assertEqual(guest.session_preflight(ROOT, 'create', 'test', 'amd64'), 'port_unavailable')
            listener.listen.assert_called_once_with(1)

    def test_connected_gate_requires_all_network_evidence(self):
        evidence = dict(proxy_returns_public_ipv4=True, direct_public_blocked=True, direct_drop_observed=True,
                        expected_public_egress=True)
        settings = self.settings | {'EXPECTED_EGRESS_IP': '192.0.2.4'}
        with patch.object(wsl_desktop.verify, 'runtime') as runtime:
            for missing in evidence:
                current = evidence.copy()
                del current[missing]
                runtime.side_effect = lambda root, checks, *args, **kwargs: checks.update(current)
                with self.assertRaises(ValueError):
                    wsl_desktop.check_egress(ROOT, ROOT, settings)
            current = evidence
            wsl_desktop.check_egress(ROOT, ROOT, settings)
            runtime.assert_called_with(ROOT, evidence, False, local_engine=True, workspace=ROOT, egress_only=True)

    def test_viewer_extracts_only_der_public_key(self):
        key = bytes.fromhex('3009300306012a03020001')
        fields = bytes.fromhex('020101') + bytes.fromhex('3003020101') * 4
        for version in (b'', bytes.fromhex('a003020102')):
            body = version + fields + key
            der = bytes((48, len(body) + 2, 48, len(body))) + body
            self.assertEqual(viewer.public_key_pin(der), base64.b64encode(hashlib.sha256(key).digest()).decode())
            for invalid in (der[:-1], der + b'x', b'\x30\x80', b'\x30\x81\x01x', der.replace(key, b'z' * len(key))):
                with self.assertRaises(ValueError):
                    viewer.public_key_pin(invalid)

    def test_viewer_never_opens_on_changed_certificate_or_closed_session(self):
        owner = Mock()
        owner.poll.return_value = None
        with patch.object(viewer, 'executable', return_value=ROOT / 'browser'), \
                patch.object(viewer.socket, 'create_connection') as connect, patch.object(viewer.ssl, 'SSLContext') as context, \
                patch.object(subprocess, 'Popen') as launch:
            context.return_value.wrap_socket.return_value.__enter__.return_value.getpeercert.return_value = b'wrong'
            self.assertFalse(viewer.launch(3001, viewer.ssl.DER_cert_to_PEM_cert(b'expected'), owner))
            connect.assert_called_once_with(('127.0.0.1', 3001), timeout=3)
            owner.poll.side_effect = [None, 1]
            with patch.object(viewer, 'verify_endpoint', return_value='pin'):
                self.assertFalse(viewer.launch(3001, 'expected', owner))
            launch.assert_not_called()

    def test_viewer_uses_private_profile_and_cleans_on_exit(self):
        owner = Mock()
        owner.poll.return_value = None
        with patch.object(viewer, 'executable', return_value=ROOT / 'browser'), \
                patch.object(viewer, 'verify_endpoint', return_value='pin'), patch.object(viewer.threading, 'Thread') as thread, \
                patch.object(subprocess, 'Popen') as launch:
            self.assertTrue(viewer.launch(34567, 'expected', owner))
            command = launch.call_args.args[0]
            self.assertIn('--app=https://127.0.0.1:34567/', command)
            self.assertIn('--ignore-certificate-errors-spki-list=pin', command)
            self.assertNotIn('--ignore-certificate-errors', command)
            self.assertNotIn('--no-sandbox', command)
            folder = Path(next(item.split('=', 1)[1] for item in command if item.startswith('--user-data-dir=')))
            self.assertTrue(folder.is_dir())
            thread.call_args.kwargs['target']()
            launch.return_value.wait.assert_called_once_with()
            self.assertFalse(folder.exists())

    def test_observe_never_enters_guest_or_leaks_inventory(self):
        with patch.object(windows, 'query', side_effect=[self.inventory, self.running]) as query:
            report = windows.inspect_windows()
        self.assertEqual(report['next'], 'ask_before_probe')
        self.assertNotIn('private-name', json.dumps(report))
        self.assertEqual([call.args[1:] for call in query.call_args_list],
                         [('--list', '--quiet'), ('--list', '--running', '--quiet')])
        self.assertFalse(report['engine_checked'])

    def test_stopped_or_foreign_distro_not_started(self):
        for outputs in ([self.inventory, b'other'], [b'AgentHarbor-Lab-old'], [b'Ubuntu-24.04'], [b''],
                        [self.running + b'\nagentharbor-lab'], [self.inventory, b'agentharbor-lab']):
            with patch.object(windows, 'query', side_effect=outputs) as query:
                report = windows.inspect_windows(guest=True)
                self.assertEqual(report['next'], 'stop')
                self.assertEqual(query.call_count, len(outputs))
                self.assertFalse(report['deployment'])

    def test_wake_is_session_only_and_never_selects_another_guest(self):
        with patch.object(subprocess, 'Popen') as launch, patch.object(sys, 'stderr', io.StringIO()):
            for action in ('probe', 'engine', 'recovery', 'loopback'):
                with patch.object(sys, 'argv', ['tool', action, '--wake', '--confirm']), self.assertRaises(SystemExit):
                    windows.main()
            for wake, replies in ((False, [self.inventory, b'']), (True, [b'Ubuntu']),
                                  (True, [self.inventory, b'', b'other']),
                                  (True, [self.inventory, b'', self.inventory, self.running])):
                with patch.object(windows, 'query', side_effect=replies):
                    if len(replies) > 2:
                        with self.assertRaises(windows.SessionFailure):
                            windows.workspace_session(None, 'resume', Mock(), cache='reuse', wake=wake)
                    else:
                        result = windows.workspace_session(None, 'resume', Mock(), cache='reuse', wake=wake)
                        self.assertFalse(result['ok'])
            launch.assert_not_called()

    def test_wake_holds_session_until_engine_rechecked_before_any_payload(self):
        for ready, valid in ((False, False), (True, False), (True, True)):
            replies = [self.inventory, b'', self.inventory, b'']
            if ready:
                checks = self.checks | dict.fromkeys(windows.ENGINE_CHECKS, valid)
                replies.extend([self.inventory, self.running, json.dumps(checks).encode()])
            with patch.object(windows, 'query', side_effect=replies), patch.object(subprocess, 'Popen') as launch:
                process = launch.return_value.__enter__.return_value
                stream = process.stdin.__enter__.return_value
                process.stdout.readline.side_effect = [b'engine-ready\r\n' if ready else b'private\n', b'profile_missing\n']
                stages = []
                def start():
                    return windows.workspace_session(None, 'resume', Mock(), settings=self.settings, cache='reuse',
                                                     wake=True, progress=stages.append)
                if not ready:
                    with self.assertRaises(windows.SessionFailure) as failure:
                        start()
                    self.assertEqual(failure.exception.stage, 'wake')
                else:
                    report = start()
                    self.assertTrue(report['wake_requested'])
                    self.assertFalse(report['ok'])
                command = launch.call_args.args[0]
                self.assertEqual(command[1:5], ['--distribution', 'AgentHarbor-Lab', '--cd', '/'])
                self.assertEqual(command[-4:-2], ['--wake', '--connected-resume'])
                self.assertLess(len(subprocess.list2cmdline([str(item) for item in command])), 32767)
                self.assertNotIn(self.settings['SS_PASSWORD'], str(command))
                self.assertIn('wake', stages)
                if valid:
                    self.assertEqual(report['error'], 'profile_missing')
                    self.assertEqual(stream.write.call_count, 1)
                    self.assertRegex(stream.write.call_args.args[0], rb'^[a-f0-9]{64}\n$')
                else:
                    stream.write.assert_not_called()

    def test_guest_waits_for_active_service_then_requires_full_engine_check(self):
        with patch.object(guest, 'inspect_guest') as inspect, patch.object(guest, 'system_output') as status, \
                patch.object(guest, 'require_engine') as require, patch.object(sys, 'stdout', io.StringIO()) as output, \
                patch.object(windows.time, 'sleep') as sleep:
            inspect.side_effect = [self.checks | {'docker_socket': False}, self.checks.copy(), self.checks.copy()]
            status.side_effect = ['activating', 'active']
            guest.wait_for_engine()
            self.assertEqual(sleep.call_count, 2)
            require.assert_called_once_with()
            self.assertEqual(output.getvalue(), 'engine-ready\n')
            inspect.side_effect = [self.checks | {'no_shared_mounts_seen': False}, self.checks | {'docker_socket': False}]
            with self.assertRaises(ValueError):
                guest.wait_for_engine()
            with patch.object(windows.time, 'monotonic', side_effect=[0, 46]), self.assertRaises(TimeoutError):
                guest.wait_for_engine()
            self.assertEqual(output.getvalue(), 'engine-ready\n')

    def test_explicit_probe_fixed_command_and_sanitized_result(self):
        results = [subprocess.CompletedProcess([], 0, output) for output in
                   (self.inventory, self.running, json.dumps(self.checks).encode())]
        with patch.object(subprocess, 'run', side_effect=results) as run:
            report = windows.inspect_windows(guest=True)
        self.assertEqual(report['next'], 'ask_before_engine')
        self.assertFalse(report['deployment'])
        command = run.call_args.args[0]
        self.assertEqual(command[1:], ['--distribution', 'AgentHarbor-Lab', '--cd', '/', '--exec',
                                       '/usr/bin/python3', '-I', '-B', '-'])
        self.assertEqual(run.call_args.kwargs['input'], windows.GUEST.read_bytes())
        self.assertNotIn('shell', run.call_args.kwargs)
        self.assertEqual(run.call_args.kwargs['timeout'], 30)

    def test_untrusted_guest_responses_fail_closed(self):
        for result in (b'private-name', b'{}', json.dumps(self.checks | {'secret': 'private-name'}).encode(),
                       json.dumps(self.checks | {'regular_user': 1}).encode(),
                       subprocess.TimeoutExpired('private-name', 30), subprocess.CalledProcessError(1, 'private-name')):
            with patch.object(windows, 'query', side_effect=[self.inventory, self.running, result]):
                report = windows.inspect_windows(guest=True)
                self.assertEqual(report['error'], 'probe_incomplete')
                self.assertNotIn('private-name', json.dumps(report))
        with patch.object(windows, 'query', side_effect=[self.inventory, self.running,
                          json.dumps(self.checks | {'no_shared_mounts_seen': False}).encode()]):
            self.assertEqual(windows.inspect_windows(guest=True)['next'], 'stop')

    def test_mounts(self):
        root = '23 1 8:32 / / rw - ext4 /dev/sdc rw\n'
        self.assertEqual(guest.mounts(root), (True, True))
        for shared in ('9p', 'drvfs', 'virtiofs', 'cifs'):
            self.assertEqual(guest.mounts(root + f'24 1 8:33 / /mnt/c rw - {shared} C: rw'), (True, False))
        self.assertEqual(guest.mounts(root.replace('ext4', 'overlay')), (False, True))
        self.assertEqual(guest.mounts(root + '24 1 8:33 / /run/docker.sock rw - tmpfs tmpfs rw'), (True, False))

    def test_engine_query_is_explicit_and_response_is_allowlisted(self):
        flags = self.checks | dict.fromkeys(windows.ENGINE_CHECKS, True)
        for checks, expected in ((flags, 'manual_validation'), (flags | {'no_containers': False}, 'stop'),
                                 (self.checks, 'stop'), (flags | {'secret': 'private-name'}, 'stop'),
                                 (flags | {'regular_user': False}, 'stop'), (flags | {'compose_version': 1}, 'stop')):
            with patch.object(windows, 'query', side_effect=[self.inventory, self.running, json.dumps(checks)]) as query:
                report = windows.inspect_windows(engine=True)
            self.assertEqual(query.call_args.args[-1], '--engine')
            self.assertEqual(report['next'], expected)
            self.assertFalse(report['deployment'])
            self.assertNotIn('private-name', json.dumps(report))
            if checks == self.checks:
                self.assertEqual(report['error'], 'engine_unconfirmed')
        with patch.object(windows, 'query', side_effect=[self.inventory, self.running, json.dumps(flags)]):
            self.assertEqual(windows.inspect_windows(guest=True)['error'], 'probe_incomplete')
        with patch.object(windows, 'query', side_effect=[self.inventory, b'']) as query:
            self.assertEqual(windows.inspect_windows(engine=True)['guest'], 'stopped')
            self.assertEqual(query.call_count, 2)

    def test_engine_never_contacted_without_consent_or_baseline(self):
        with patch.object(guest, 'inspect_guest', return_value=self.checks.copy()), patch.object(guest, 'engine_info') as info:
            self.assertEqual(guest.probe(), self.checks)
            for key in windows.CHECKS:
                with patch.object(guest, 'inspect_guest', return_value=self.checks | {key: False}):
                    self.assertFalse(guest.probe(True)[key])
            info.assert_not_called()

    def test_engine_fields_and_compose_isolation(self):
        info = dict(Architecture='x86_64', OSType='linux', KernelVersion='test', DockerRootDir='/var/lib/docker',
                    Containers=0, SecurityOptions=['name=seccomp,profile=builtin'], Name='private-name')
        with patch.object(guest, 'engine_info', return_value=info), patch.object(guest.platform, 'release', return_value='test'), \
                patch.object(subprocess, 'check_output', return_value='v5.7.1\n') as run:
            self.assertEqual(guest.engine_checks(), dict.fromkeys(windows.ENGINE_CHECKS, True))
            self.assertEqual(run.call_args.args[0], ('/usr/bin/docker', '--host=unix:///run/docker.sock', 'compose', 'version', '--short'))
            self.assertEqual(set(run.call_args.kwargs['env']), {'HOME', 'PATH', 'LC_ALL'})
            info.update(Architecture='arm64', KernelVersion='other', DockerRootDir='/shared', Containers=False,
                        SecurityOptions=['name=seccomp,profile=unconfined'])
            run.side_effect = subprocess.TimeoutExpired('private-name', 3)
            self.assertEqual(guest.engine_checks(), dict.fromkeys(windows.ENGINE_CHECKS, False))

    def test_engine_transport_checks_peer_before_single_read(self):
        endpoint = Mock()
        endpoint.resolve.return_value = endpoint
        endpoint.is_mount.return_value = False
        endpoint.lstat.return_value = Mock(st_mode=stat.S_IFSOCK | 0o660, st_uid=0)
        client = MagicMock()
        client.__enter__.return_value = client
        with patch.object(guest, 'ENGINE', endpoint), patch.object(guest.socket, 'socket', return_value=client), \
                patch.object(guest.socket, 'AF_UNIX', 1, create=True), \
                patch.object(guest.socket, 'SO_PEERCRED', 17, create=True), patch.object(guest, 'daemon_pid', return_value=123) as pid, \
                patch.object(guest, 'system_output', return_value='ActiveState=inactive') as unit:
            for peer, uid in ((456, 0), (123, 1000), (1, 0)):
                client.getsockopt.return_value = struct.pack('3i', peer, uid, 0)
                with self.assertRaises(ValueError):
                    guest.engine_info()
            client.sendall.assert_not_called()
            unit.return_value = 'ActiveState=active\nTriggers=docker.service\nListen=/run/docker.sock (Stream)'
            client.makefile.return_value = io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}')
            self.assertEqual(guest.engine_info(), {})
            client.sendall.assert_called_once_with(b'GET /v1.47/info HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
            client.getsockopt.return_value = struct.pack('3i', 123, 0, 0)
            pid.side_effect = [123, 456]
            with self.assertRaises(ValueError):
                guest.engine_info()
            self.assertEqual(client.sendall.call_count, 1)

    def test_trial_stream_is_bounded_and_always_cleaned(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            staging = root / 'stage'
            staging.mkdir()
            folder = root / '样本 01'
            folder.mkdir()
            payload = bytes(range(256)) * 4097
            name = hashlib.sha256(payload).hexdigest()
            source = folder / name
            source.write_bytes(payload)
            (folder / 'private').write_bytes(b'unrelated')
            stream = io.BytesIO()
            report = windows.transfer(stream, {name: source})
            self.assertEqual(report, {'files': 1, 'bytes': len(payload)})
            data = stream.getvalue()
            self.assertNotIn(b'unrelated', data)
            self.assertEqual(guest.rehearse(io.BytesIO(data), staging), report)
            self.assertFalse(list(staging.iterdir()))
            for broken in (data[:-1], data + b'extra', data[:-1] + b'!', b'[["../private",1]]\nx',
                           json.dumps([[name, 4 * 1024**3]]).encode()):
                with self.assertRaises(ValueError):
                    guest.rehearse(io.BytesIO(broken), staging)
                self.assertFalse(list(staging.iterdir()))
            source.write_bytes(b'not-authorized')
            output = io.BytesIO()
            with self.assertRaises(ValueError):
                windows.transfer(output, {name: source})
            self.assertNotIn(b'not-authorized', output.getvalue())

    def test_trial_requires_current_engine_and_running_target(self):
        with patch.object(windows, 'inspect_windows', return_value={'next': 'stop'}) as inspect, \
                patch.object(windows, 'query', return_value=b'') as query, patch.object(subprocess, 'Popen') as launch:
            self.assertFalse(windows.transfer_trial({})['ok'])
            inspect.assert_called_once_with(engine=True)
            query.assert_not_called()
            inspect.return_value = {'next': 'manual_validation', 'deployment': False}
            self.assertFalse(windows.transfer_trial({})['ok'])
            launch.assert_not_called()
            query.return_value = self.running
            process = launch.return_value.__enter__.return_value
            process.stdout.read.return_value = b'{"files":1,"bytes":12}'
            process.wait.return_value = 0
            with patch.object(windows, 'transfer', return_value={'files': 1, 'bytes': 12}):
                result = windows.transfer_trial({})
                self.assertTrue(result['ok'])
                self.assertFalse(result['deployment'])
                command = launch.call_args.args[0]
                self.assertEqual(command[1:5], ['--distribution', windows.DISTRO, '--cd', '/'])
                self.assertEqual(command[-1], '--trial')
                process.stdout.read.return_value = b'{"files":1,"bytes":11}'
                with self.assertRaises(ValueError):
                    windows.transfer_trial({})

    @unittest.skipIf(sys.platform == 'win32', 'Guest directory locks require Unix')
    def test_workspace_identity_survives_disconnect_and_rejects_substitution(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(guest, 'workspace_home') as home, \
                patch.object(guest, 'require_engine'), patch.object(guest, 'empty_engine', return_value=True), \
                patch.object(wsl_desktop, 'preview') as preview, patch.object(sys, 'path', list(sys.path)), \
                patch.object(guest.socket, 'socket'), patch.object(sys, 'stdout', io.StringIO()) as output:
            parent = Path(temp).resolve()
            home.return_value = parent
            profile = parent / '.agent-harbor-lab'
            data = profile / 'webtop-data'
            templates = windows.lab_templates(True)
            digest = hashlib.sha256(templates).hexdigest()
            body = json.dumps([[hashlib.sha256(b'x').hexdigest(), 1]]).encode() + b'\nxbegin-session\n'

            def session(mode, end=b'stop\n'):
                return guest.workspace_session(io.BytesIO(digest.encode() + b'\n' + templates + body + end), parent, digest, mode)

            def run(root, arch, runner, docker, seconds, stream, *, workspace, ready):
                self.assertEqual(workspace, profile)
                self.assertEqual(arch, 'amd64')
                if not data.exists():
                    (data / '.config').mkdir(parents=True)
                    (data / 'sample').write_bytes(b'saved')
                ready()
                if not stream.read():
                    raise EOFError()
                self.assertEqual((data / 'sample').read_bytes(), b'saved')

            preview.side_effect = run
            with self.assertRaises(ValueError):
                session('resume')
            self.assertIn('profile_missing', output.getvalue())
            with self.assertRaises(EOFError):
                session('create', b'')
            with self.assertRaises(ValueError):
                session('create')
            self.assertIn('profile_exists', output.getvalue())
            self.assertEqual(session('resume'), dict(files=1, bytes=1, workspace='resume', retained=True, stopped=True))
            with self.assertRaises(ValueError):
                guest.check_profile(profile, 'other-version', 'amd64')
            data.rename(profile / 'original')
            data.symlink_to(profile / 'original', target_is_directory=True)
            with self.assertRaises(ValueError):
                session('resume')
            data.unlink()
            (data / '.config').mkdir(parents=True)
            with self.assertRaises(ValueError):
                session('resume')
            self.assertEqual(preview.call_count, 2)
            self.assertEqual(list(parent.iterdir()), [profile])

    @unittest.skipIf(sys.platform == 'win32', 'Guest directory locks require Unix')
    def test_connected_profile_is_separate_and_does_not_store_key(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(guest, 'workspace_home') as home, \
                patch.object(guest, 'require_engine'), patch.object(guest, 'empty_engine', return_value=True), \
                patch.object(wsl_desktop, 'preview') as preview, patch.object(sys, 'path', list(sys.path)), \
                patch.object(guest.socket, 'socket'), patch.object(sys, 'stdout', io.StringIO()) as output:
            parent = Path(temp).resolve()
            home.return_value = parent
            profile = parent / '.agent-harbor-connected'
            offline = parent / '.agent-harbor-lab'
            offline.mkdir()
            templates = windows.lab_templates(True)
            digest = hashlib.sha256(templates).hexdigest()
            body = json.dumps([[hashlib.sha256(b'x').hexdigest(), 1]]).encode() + b'\nxbegin-session\n'

            def session(mode, settings):
                identity = guest.profile_digest(digest, settings).encode() + b'\n'
                stream = io.BytesIO(identity + templates + body + json.dumps(settings).encode() + b'\nstop\n')
                return guest.workspace_session(stream, parent, digest, mode, connected=True)

            def run(root, arch, runner, docker, seconds, stream, *, workspace, ready, settings, resume):
                self.assertEqual(workspace, profile)
                self.assertEqual(stream.read(), b'stop\n')
                self.assertEqual(arch, 'amd64')
                if not resume:
                    (profile / 'webtop-data/.config').mkdir(parents=True)
                defaults = wsl_desktop.prepare.read_env(root / '.env.example')
                config = json.loads(wsl_desktop.prepare.render(root, defaults | {'EGRESS_MODE': 'shadowsocks'} | settings))
                self.assertEqual(config['outbounds'][0]['password'], settings['SS_PASSWORD'])
                self.assertEqual(config['dns']['servers'][0]['detour'], 'egress')
                ready()
                return 'awaiting_consent'

            preview.side_effect = run
            created = session('create', self.settings)
            self.assertTrue(created['egress'])
            self.assertEqual(created['chrome'], 'awaiting_consent')
            updated = self.settings | {'SS_PASSWORD': 'AgICAgICAgICAgICAgICAg=='}
            self.assertTrue(session('resume', updated)['retained'])
            with self.assertRaises(ValueError):
                session('resume', updated | {'EGRESS_SERVER_IP': '192.0.2.5'})
            self.assertEqual(preview.call_count, 2)
            self.assertFalse(any(offline.iterdir()))
            self.assertEqual(set(parent.iterdir()), {offline, profile})
            persisted = (profile / 'identity.json').read_text()
            for settings in (self.settings, updated):
                self.assertNotIn(settings['SS_PASSWORD'], persisted + output.getvalue() + json.dumps(created))

    def test_session_stop_requires_matching_receipt(self):
        receipt = dict(files=2, bytes=12, workspace='resume', stopped=True, retained=True)
        with patch.object(windows, 'inspect_windows', return_value={'next': 'manual_validation', 'deployment': False}), \
                patch.object(windows, 'query', return_value=self.running), patch.object(subprocess, 'Popen') as launch, \
                patch.object(windows, 'transfer', side_effect=lambda *args: dict(files=2, bytes=12)), \
                patch.object(windows.bundle_check, 'verified_files') as files, patch.object(windows, 'check_desktop') as check:
            process = launch.return_value.__enter__.return_value
            process.wait.return_value = 0
            process.stdout.readline.side_effect = itertools.cycle([b'transfer-ready\n', b'images\n', b'isolation\n', b'https\n'])
            wait = Mock()
            process.stdout.read.return_value = json.dumps(receipt).encode()
            result = windows.workspace_session('folder', 'resume', wait)
            files.assert_called_once_with('folder', 'amd64', 'base')
            self.assertEqual(launch.call_args.args[0][-2], '--resume')
            check.assert_called_once_with(process, False)
            wait.assert_called_once_with(process, check.return_value)
            self.assertEqual(result['session'], receipt)
            writes = process.stdin.__enter__.return_value.write.call_args_list
            self.assertEqual([call.args[0] for call in writes[-2:]], [b'begin-session\n', b'stop\n'])
            for change in ({'workspace': 'create'}, {'retained': 1}, {'stopped': False}, {'private': 'data'}):
                process.stdout.read.return_value = json.dumps(receipt | change).encode()
                with self.assertRaises(ValueError):
                    windows.workspace_session('folder', 'resume', wait)

    def test_cached_resume_does_not_read_or_send_a_bundle(self):
        with patch.object(windows, 'inspect_windows', return_value={'next': 'manual_validation', 'deployment': False}), \
                patch.object(windows, 'query', return_value=self.running), patch.object(subprocess, 'Popen') as launch, \
                patch.object(windows, 'transfer') as transfer, patch.object(windows.bundle_check, 'verified_files') as files, \
                patch.object(windows, 'check_desktop'):
            process = launch.return_value.__enter__.return_value
            process.wait.return_value = 0
            events = [b'transfer-ready\n', b'cache\n', b'images\n', b'isolation\n', b'https\n']
            process.stdout.readline.side_effect = itertools.cycle(events)
            receipt = dict(files=0, bytes=0, workspace='resume', cache='reuse', stopped=True, retained=True)
            process.stdout.read.return_value = json.dumps(receipt).encode()
            result = windows.workspace_session(None, 'resume', Mock(), cache='reuse')
            self.assertEqual(result['session'], receipt)
            self.assertEqual(launch.call_args.args[0][-1], 'reuse')
            self.assertEqual(launch.call_args.args[0][-3], '--resume')
            for change in ({'files': 34}, {'bytes': False}, {'cache': 'save'}):
                process.stdout.read.return_value = json.dumps(receipt | change).encode()
                with self.assertRaises(windows.SessionFailure):
                    windows.workspace_session(None, 'resume', Mock(), cache='reuse')
            process.stdout.readline.side_effect = [b'transfer-ready\n', b'cache\n', b'']
            stream = process.stdin.__enter__.return_value
            stream.reset_mock()
            with self.assertRaises(windows.SessionFailure) as error:
                windows.workspace_session(None, 'resume', Mock(), cache='reuse', settings=self.settings)
            self.assertEqual(error.exception.stage, 'cache')
            self.assertNotIn(self.settings['SS_PASSWORD'], str(stream.write.call_args_list))
            files.assert_not_called()
            transfer.assert_not_called()

    def test_cache_resume_cli_without_folder_starts_session(self):
        with patch.object(sys, 'argv', ['tool', 'resume', '--cache', 'reuse', '--confirm']), \
                patch.object(sys, 'stdin', Mock(isatty=lambda: True)), patch.object(sys, 'stdout', io.StringIO()), \
                patch.object(windows, 'workspace_session', return_value={'ok': True}) as session:
            self.assertEqual(windows.main(), 0)
            session.assert_called_once_with(None, 'resume', windows.terminal_session, cache='reuse', wake=False,
                                            progress=session.call_args.kwargs['progress'])

    def test_cache_mode_rejected_before_entering_guest(self):
        with patch.object(windows, 'inspect_windows') as inspect:
            for folder, mode, cache in [(None, 'create', 'reuse'), ('folder', 'resume', 'reuse'),
                                        (None, 'resume', 'save'), ('folder', 'resume', 'unknown')]:
                with self.assertRaises(ValueError):
                    windows.workspace_session(folder, mode, Mock(), cache=cache)
            for args in (['create', '--cache', 'reuse'], ['resume', '--cache', 'reuse', '--folder', 'test'],
                         ['trial', '--cache', 'save', '--folder', 'test'], ['resume', '--cache', 'save']):
                with patch.object(sys, 'argv', ['tool', *args, '--confirm']), patch.object(sys, 'stderr'), \
                        patch.object(sys, 'stdin', Mock(isatty=Mock(return_value=True))), self.assertRaises(SystemExit) as error:
                    windows.main()
                self.assertEqual(error.exception.code, 2)
            inspect.assert_not_called()

    @unittest.skipIf(sys.platform == 'win32', 'Guest cache needs Unix permissions')
    def test_cache_contains_only_verified_base_and_rejects_drift(self):
        payloads = [b'image config', b'firewall package', b'Chrome package']
        image, package, chrome = [hashlib.sha256(data).hexdigest() for data in payloads]
        packages = {'firewall.apk': package}

        def validate(folder, values, architecture):
            windows.offline.verified(folder, 'firewall.apk', package)
            return {}, {image: windows.offline.verified(folder, image, image)}

        with tempfile.TemporaryDirectory() as temp, patch.object(windows.offline, 'pins', return_value=({}, {}, packages)), \
                patch.object(windows.offline, 'validate', side_effect=validate):
            home = Path(temp).resolve()
            cache = home / '.agent-harbor-base-amd64'
            with tempfile.TemporaryDirectory(dir=home) as first:
                root = Path(first)
                (root / '.env.example').touch()
                images = root / 'images'
                images.mkdir()
                for name, data in zip([image, package, chrome], payloads):
                    (images / name).write_bytes(data)
                    (images / name).chmod(0o600)
                wsl_desktop.cache_base(root, home, 'amd64', 'save')
                self.assertEqual(set(cache.iterdir()), {cache / image, cache / 'firewall.apk'})
                self.assertFalse((images / 'firewall.apk').exists())
            (home / '.env.example').touch()
            images = home / 'images'
            images.mkdir()
            wsl_desktop.cache_base(home, home, 'amd64', 'reuse')
            self.assertTrue((images / image).samefile(cache / image))
            self.assertTrue((images / package).samefile(cache / 'firewall.apk'))
            for path in images.iterdir():
                path.unlink()
            extra = cache / 'extra'
            extra.symlink_to(home / '.env.example')
            with self.assertRaises(ValueError):
                wsl_desktop.cache_base(home, home, 'amd64', 'reuse')
            extra.unlink()
            (cache / image).write_bytes(b'bad')
            for action in ('save', 'reuse'):
                with self.assertRaises(ValueError):
                    wsl_desktop.cache_base(home, home, 'amd64', action)
            self.assertFalse(any(images.iterdir()))
            self.assertEqual((cache / image).read_bytes(), b'bad')

    def test_interaction_boundary_is_required_and_separate_from_events(self):
        digest = hashlib.sha256(b'x').hexdigest()
        payload = json.dumps([[digest, 1]]).encode() + b'\nx'
        for suffix in (b'', b'begin-interaction', b'uploaded\n'):
            with tempfile.TemporaryDirectory() as temp, self.assertRaises(ValueError):
                guest.receive_blobs(io.BytesIO(payload + suffix), Path(temp), interaction=True)
        with tempfile.TemporaryDirectory() as temp:
            stream = io.BytesIO(payload + b'begin-interaction\nuploaded\n')
            self.assertEqual(guest.receive_blobs(stream, Path(temp), interaction=True), dict(files=1, bytes=1))
            self.assertEqual(stream.read(), b'uploaded\n')

    def test_interaction_requires_explicit_desktop_authorization(self):
        for args in (['desktop'], ['desktop', '--confirm', '--preview'], ['trial', '--confirm']):
            with patch.object(sys, 'argv', ['tool', *args, '--folder', 'test', '--interaction']), \
                    patch.object(sys, 'stderr', io.StringIO()), self.assertRaises(SystemExit) as error:
                windows.main()
            self.assertEqual(error.exception.code, 2)

    def test_browser_protocol_requires_order_and_clean_exit(self):
        identifier = b'0123456789abcdef\n'
        commands = identifier + b'disconnect\nreconnect\n'
        events = b'uploaded\r\ndisconnected\nverified\n'
        for requests, replies, code in ((commands, events, 0), (commands, events, 1), (commands, events[:-1], 0),
                                         (commands, b'verified\n', 0), (identifier + b'reconnect\n', events, 0),
                                         (b'other\n', events, 0)):
            process = Mock(stdout=io.BytesIO(requests), stdin=io.BytesIO())
            with patch.object(subprocess, 'Popen') as launch:
                browser = launch.return_value.__enter__.return_value
                browser.stdout = io.BytesIO(replies)
                browser.wait.return_value = code
                if requests == commands and replies == events and not code:
                    windows.browser_trial(process, 'certificate')
                    self.assertEqual(process.stdin.getvalue(), events.replace(b'\r', b''))
                    self.assertEqual([call.args[0] for call in browser.stdin.write.call_args_list][1:],
                                     [b'disconnect\n', b'reconnect\n'])
                else:
                    with self.assertRaises(ValueError):
                        windows.browser_trial(process, 'certificate')
                    self.assertNotIn(b'verified', process.stdin.getvalue())

    def test_internal_chrome_requires_explicit_mode_and_complete_bundle(self):
        with patch.object(windows.bundle_check, 'verified_files') as files, patch.object(windows, 'transfer_trial') as trial, \
                patch.object(sys, 'stdout', io.StringIO()), patch.object(sys, 'stderr', io.StringIO()):
            for args in (['desktop'], ['desktop', '--confirm', '--preview'], ['desktop', '--confirm', '--interaction'],
                         ['trial', '--confirm']):
                with patch.object(sys, 'argv', ['tool', *args, '--folder', 'test', '--chrome']), self.assertRaises(SystemExit):
                    windows.main()
            files.assert_not_called()
            trial.return_value = {'ok': True}
            with patch.object(sys, 'argv', ['tool', 'desktop', '--confirm', '--folder', 'test', '--chrome']):
                self.assertEqual(windows.main(), 0)
            files.assert_called_once_with(Path('test'), 'amd64', 'chrome')
            trial.assert_called_once_with(files.return_value, desktop=True, preview=False, interaction=False, chrome=True)

    def test_internal_chrome_verifies_install_before_launch_and_observes_only(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(wsl_desktop.time, 'sleep'):
            root = Path(directory).resolve()
            payload = b'synthetic chrome'
            digest = hashlib.sha256(payload).hexdigest()
            spec = dict(architecture='amd64', layer_digest='sha256:' + digest, layer_size=len(payload),
                        observed_package_version='1.0')
            for folder in ('images', 'tools', 'policies'):
                (root / folder).mkdir()
            (root / 'apps.lock.json').write_text(json.dumps({'chrome': spec}))
            (root / 'tools/install-proot-app.py').write_text('fixture')
            (root / 'policies/chrome-managed.json').write_text('policy')
            layer = root / 'webtop-data/proot-apps/ghcr.io_linuxserver_proot-apps_chrome'
            policy = layer / 'etc/opt/chrome/policies/managed/sandbox-proxy.json'
            policy.parent.mkdir(parents=True)
            marker = layer / 'SHALAYER'
            marker.write_text(spec['layer_digest'])
            archive = root / 'images' / digest
            archive.write_bytes(b'wrong')
            runner = Mock()
            with self.assertRaises(ValueError):
                wsl_desktop.chrome_trial(root, runner)
            runner.assert_not_called()
            archive.write_bytes(payload)

            def response(**changes):
                app = dict(installed=True, running=False, first_run=False, version='1.0') | changes
                return subprocess.CompletedProcess([], 0, json.dumps(dict(apps=dict(chrome=app), desktop_ready=True, busy=False)))

            for content, version, layer_id in [('other', '1.0', spec['layer_digest']), ('policy', '2.0', spec['layer_digest']),
                                                ('policy', '1.0', 'incorrect')]:
                policy.write_text(content)
                marker.write_text(layer_id)
                runner.reset_mock()
                runner.side_effect = [Mock(), response(version=version)]
                with self.assertRaises(ValueError):
                    wsl_desktop.chrome_trial(root, runner)
                self.assertEqual(runner.call_count, 2)
            marker.write_text(spec['layer_digest'])
            for consent, expected in ((True, 'awaiting_consent'), (False, 'window')):
                runner.reset_mock()
                runner.side_effect = [Mock(), response(), Mock(), response(first_run=consent, running=True)]
                self.assertEqual(wsl_desktop.chrome_trial(root, runner), expected)
                install, before, launch, after = runner.call_args_list
                self.assertEqual(install.args[:5], ('exec', '-i', '-u', 'abc', 'sandbox-webtop'))
                self.assertEqual(install.args[-1], '--offline-stdin')
                self.assertEqual(Path(install.kwargs['stdin'].name), archive)
                self.assertIn("controls.start('open-browser')", launch.args[-1])
                self.assertEqual((before.args[-1], after.args[-1]), ('status', 'status'))
            archive.unlink()
            profile = root / 'separate'
            profile.mkdir()
            (root / 'webtop-data').rename(profile / 'webtop-data')
            runner.reset_mock()
            runner.side_effect = [response()]
            with self.assertRaises(ValueError):
                wsl_desktop.chrome_trial(root, runner, workspace=profile, resume=True,
                                         installed=Mock(side_effect=ValueError('proxy failed')))
            self.assertEqual(runner.call_count, 1)
            runner.reset_mock()
            runner.side_effect = [response(), Mock(), response(running=True)]
            self.assertEqual(wsl_desktop.chrome_trial(root, runner, workspace=profile, resume=True), 'window')
            self.assertNotIn('install-chrome', str(runner.call_args_list))

    def test_desktop_templates_are_public_and_bounded(self):
        data = windows.lab_templates(desktop=True)
        templates = json.loads(data)
        self.assertLess(len(data), 4 * 1024**2)
        self.assertIn('desktop/ime/index-dashboard.html', templates)
        self.assertIn('seed/home/.config/i3/config', templates)
        self.assertNotIn('.env', templates)
        self.assertNotIn('config/sing-box.json', templates)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for extra in ('desktop/../.env', 'seed/home/../../outside', 'tools/harbor.py'):
                invalid = json.dumps(templates | {extra: 'private'}).encode() + b'\n'
                with self.assertRaises(ValueError):
                    guest.receive_templates(io.BytesIO(invalid), root, hashlib.sha256(invalid).hexdigest(), True)
            guest.receive_templates(io.BytesIO(data), root, hashlib.sha256(data).hexdigest(), True)
            self.assertTrue((root / 'tools/wsl_desktop.py').is_file())

    def test_desktop_requires_matching_certificate_page_and_explicit_preview(self):
        process = MagicMock()
        ready = {'certificate': hashlib.sha256(b'fixture').hexdigest()}
        process.stdout.readline.return_value = json.dumps(ready).encode() + b'\n'
        with patch.object(windows.http.client, 'HTTPSConnection') as connect, patch('webbrowser.open') as browser:
            connection = connect.return_value
            connection.sock.getpeercert.return_value = b'unrelated'
            with self.assertRaises(ValueError):
                windows.check_desktop(process, True)
            connection.request.assert_not_called()
            connection.sock.getpeercert.return_value = b'fixture'
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 302
            with self.assertRaises(ValueError):
                windows.check_desktop(process, True)
            response.status = 200
            response.read.return_value = b'unknown'
            with self.assertRaises(ValueError):
                windows.check_desktop(process, True)
            response.read.return_value = b'__SELKIES_DEFER_INITIALIZATION'
            self.assertEqual(windows.check_desktop(process, False), windows.ssl.DER_cert_to_PEM_cert(b'fixture'))
            browser.assert_not_called()
            windows.check_desktop(process, True)
            browser.assert_called_once_with('https://127.0.0.1:3001/', new=2)
            self.assertEqual(connect.call_args.args, ('127.0.0.1', 3001))

    def test_desktop_trial_requires_separate_preview_and_cleanup(self):
        receipt = dict(files=2, bytes=12, desktop=True, cleaned=True)
        with patch.object(windows, 'inspect_windows', return_value={'next': 'manual_validation', 'deployment': False}), \
                patch.object(windows, 'query', return_value=self.running), patch.object(subprocess, 'Popen') as launch, \
                patch.object(windows, 'transfer', side_effect=lambda *args: dict(files=2, bytes=12)), \
                patch.object(windows, 'check_desktop') as check:
            process = launch.return_value.__enter__.return_value
            process.wait.return_value = 0
            for change in ({'cleaned': False}, {'desktop': 1}, {'extra': 'private'}):
                process.stdout.read.return_value = json.dumps(receipt | change).encode()
                with self.assertRaises(ValueError):
                    windows.transfer_trial({}, desktop=True)
                check.assert_called_with(process, False)
                self.assertEqual(launch.call_args.args[0][-2], '--desktop')
            process.stdout.read.return_value = json.dumps(receipt).encode()
            report = windows.transfer_trial({}, desktop=True, preview=True)
            check.assert_called_with(process, True)
            self.assertEqual(launch.call_args.args[0][-2], '--preview')
            self.assertEqual(report['desktop_trial'], receipt)
            self.assertFalse(report['deployment'])
            for change in ({}, {'chrome': True}, {'chrome': 'logged_in'}, {'chrome': 'window', 'cleaned': False}):
                process.stdout.read.return_value = json.dumps(receipt | change).encode()
                with self.assertRaises(ValueError):
                    windows.transfer_trial({}, desktop=True, chrome=True)
            for state in ('window', 'awaiting_consent'):
                process.stdout.read.return_value = json.dumps(receipt | {'chrome': state}).encode()
                report = windows.transfer_trial({}, desktop=True, chrome=True)
                self.assertEqual(report['desktop_trial']['chrome'], state)
                self.assertEqual(launch.call_args.args[0][-2], '--chrome')
                check.assert_called_with(process, False)
            with patch.object(windows, 'browser_trial') as browser:
                for change in ({}, {'interaction': 1}, {'interaction': True, 'cleaned': False}):
                    process.stdout.read.return_value = json.dumps(receipt | change).encode()
                    with self.assertRaises(ValueError):
                        windows.transfer_trial({}, desktop=True, interaction=True)
                process.stdout.read.return_value = json.dumps(receipt | {'interaction': True}).encode()
                report = windows.transfer_trial({}, desktop=True, interaction=True)
                self.assertTrue(report['desktop_trial']['interaction'])
                self.assertEqual(launch.call_args.args[0][-2], '--interaction')
                browser.assert_called_with(process, check.return_value)
                process.stdin.__enter__.return_value.write.assert_called_with(b'begin-interaction\n')
            check.side_effect = ValueError('unconfirmed')
            process.poll.return_value = None
            with self.assertRaises(ValueError):
                windows.transfer_trial({}, desktop=True)
            process.wait.assert_called_with(timeout=210)
            process.terminate.assert_not_called()

    def test_egress_templates_reject_damage_and_unexpected_paths(self):
        data = windows.lab_templates()
        expected = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for extra in ('.env', '../outside', 'native-data/chrome'):
                payload = json.dumps(json.loads(data) | {extra: 'private'}).encode() + b'\n'
                with self.assertRaises(ValueError):
                    guest.receive_templates(io.BytesIO(payload), root, hashlib.sha256(payload).hexdigest())
            with self.assertRaises(ValueError):
                guest.receive_templates(io.BytesIO(data), root, '0' * 64)
            self.assertFalse(list(root.iterdir()))
            guest.receive_templates(io.BytesIO(data), root, expected)
            for name in guest.LAB_FILES:
                self.assertEqual((root / name).read_text(encoding='utf-8'), (ROOT / name).read_text(encoding='utf-8'))

    def test_egress_rechecks_engine_after_transfer(self):
        data = windows.lab_templates()
        payload = data + json.dumps([[hashlib.sha256(b'fixture').hexdigest(), 7]]).encode() + b'\nfixture'
        with tempfile.TemporaryDirectory() as temp, patch.object(guest.os, 'umask'), \
                patch.object(guest, 'probe', return_value={'no_containers': True}), \
                patch.object(guest, 'empty_engine', side_effect=[False, True]), patch.object(guest, 'run_egress') as run:
            with self.assertRaises(ValueError):
                guest.egress_trial(io.BytesIO(payload), Path(temp), hashlib.sha256(data).hexdigest())
            run.assert_not_called()
            run.return_value = guest.PHASES
            receipt = guest.egress_trial(io.BytesIO(payload), Path(temp), hashlib.sha256(data).hexdigest())
            self.assertEqual(receipt, dict(files=1, bytes=7, phases=guest.PHASES, cleaned=True))
            self.assertFalse(list(Path(temp).iterdir()))

    def test_egress_requires_all_phases_and_cleanup(self):
        receipt = dict(files=2, bytes=12, phases=guest.PHASES, cleaned=True)
        with patch.object(windows, 'inspect_windows', return_value={'next': 'manual_validation', 'deployment': False}), \
                patch.object(windows, 'query', return_value=self.running), patch.object(subprocess, 'Popen') as launch, \
                patch.object(windows, 'transfer', side_effect=lambda *args: dict(files=2, bytes=12)):
            process = launch.return_value.__enter__.return_value
            process.wait.return_value = 0
            for change in ({'cleaned': False}, {'cleaned': 1}, {'phases': guest.PHASES[:-1]}, {'extra': 'private'}):
                process.stdout.read.return_value = json.dumps(receipt | change).encode()
                with self.assertRaises(ValueError):
                    windows.transfer_trial({}, egress=True)
            process.stdout.read.return_value = json.dumps(receipt).encode()
            report = windows.transfer_trial({}, egress=True)
            self.assertEqual(report['egress_lab'], receipt)
            self.assertFalse(report['deployment'])
            command = launch.call_args.args[0]
            self.assertEqual(command[1:5], ['--distribution', windows.DISTRO, '--cd', '/'])
            self.assertEqual(command[-2:], ['--egress-lab', hashlib.sha256(windows.lab_templates()).hexdigest()])

    def test_alpine_payload_contains_only_pinned_image(self):
        with tempfile.TemporaryDirectory() as temp:
            files = {}

            def blob(data):
                digest = hashlib.sha256(data).hexdigest()
                files[digest] = Path(temp) / digest
                files[digest].write_bytes(data)
                return 'sha256:' + digest

            config = blob(b'configuration')
            layer = blob(b'layer')
            blob(b'unrelated application')
            manifest = blob(json.dumps(dict(mediaType='test', config={'digest': config},
                                            layers=[{'digest': layer}])).encode())
            pins = ({'alpine': ('test', config)}, {'alpine': manifest}, {})
            tag = 'agent-harbor/trial:' + 'b' * 32
            with patch.object(windows.offline, 'pins', return_value=pins):
                payload = windows.alpine_payload(files, tag)
                with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
                    names = {'blobs/sha256/' + item[7:] for item in (config, layer, manifest)}
                    self.assertEqual(set(archive.getnames()), names | {'index.json', 'oci-layout'})
                    descriptor, = json.load(archive.extractfile('index.json'))['manifests']
                    self.assertEqual(descriptor['digest'], manifest)
                    self.assertEqual(descriptor['annotations']['org.opencontainers.image.ref.name'], tag)
                files[layer[7:]].write_bytes(b'changed')
                with self.assertRaises(ValueError):
                    windows.alpine_payload(files, tag)

    def test_container_trial_rechecks_target_and_requires_cleanup_receipt(self):
        with patch.object(windows, 'inspect_windows', return_value={'next': 'stop'}) as inspect, \
                patch.object(windows, 'alpine_payload', return_value=b'fixture') as pack, \
                patch.object(windows, 'query', return_value=b'') as query:
            self.assertFalse(windows.container_trial({})['ok'])
            pack.assert_not_called()
            inspect.return_value = {'next': 'manual_validation', 'deployment': False}
            self.assertFalse(windows.container_trial({})['ok'])
            query.side_effect = [self.running, b'engine_not_empty', self.running, b'private-name',
                                 self.running, b'isolated_and_removed\n']
            self.assertEqual(windows.container_trial({})['error'], 'engine_not_empty')
            with self.assertRaises(ValueError):
                windows.container_trial({})
            report = windows.container_trial({})
            self.assertTrue(report['ok'] and report['cleaned'] and report['container'])
            self.assertFalse(report['deployment'])
            command = query.call_args.args
            self.assertEqual(command[1:5], ('--distribution', windows.DISTRO, '--cd', '/'))
            self.assertEqual(command[-5], '--container')
            self.assertEqual(command[-3], hashlib.sha256(b'fixture').hexdigest())
            self.assertEqual(query.call_args.kwargs['source'], b'fixture')

    def test_firewall_payload_has_only_pinned_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'sample.apk'
            source.write_bytes(b'fixture')
            packages = {source.name: hashlib.sha256(b'fixture').hexdigest()}
            files = {source.name: source, 'other': Path(folder) / 'missing'}
            with patch.object(windows.offline, 'pins', return_value=({}, {}, packages)):
                payload = windows.firewall_payload(files, b'image')
                self.assertEqual(int.from_bytes(payload[:4], 'big'), 5)
                self.assertEqual(payload[4:9], b'image')
                with tarfile.open(fileobj=io.BytesIO(payload[9:])) as archive:
                    self.assertEqual(set(archive.getnames()), {'sample.apk', 'start.sh', 'check.sh'})
                    self.assertEqual(archive.extractfile('start.sh').read(), (ROOT / 'firewall/start.sh').read_bytes())
                source.write_bytes(b'changed')
                with self.assertRaises(ValueError):
                    windows.firewall_payload(files, b'image')

    def test_firewall_checks_namespace_port_dns_and_cleans_on_failure(self):
        builder, firewall, client = ('a' * 64, 'b' * 64, 'c' * 64)
        image = 'sha256:' + 'd' * 64
        for failure in ('port', 'namespace', 'dns', None):
            identifiers = iter([builder, firewall, client])
            counts = iter([2, 2 if failure == 'dns' else 3])

            def docker(*args, **kwargs):
                if args[0] == 'create':
                    return next(identifiers)
                if args[0] == 'commit':
                    return image
                if args[0] == 'port':
                    return '3001/tcp -> ' + ('0.0.0.0:3001' if failure == 'port' else '127.0.0.1:3001')
                if args[0] == 'exec' and args[2] == 'readlink':
                    return 'other' if failure == 'namespace' and args[1] == client else 'net:[123]'
                if args[0] == 'exec' and args[2] == 'iptables':
                    return f'2 {next(counts)} 120 REJECT tcp -- * * 0.0.0.0/0 0.0.0.0/0 tcp dpt:53 reject-with icmp-port-unreachable'
                return '0'

            with patch.object(guest, 'docker', side_effect=docker) as run, patch.object(sys, 'stdout', io.StringIO()) as output:
                if failure:
                    with self.assertRaises(ValueError):
                        guest.firewall_trial('alpine', b'source')
                    self.assertFalse(output.getvalue())
                else:
                    guest.firewall_trial('alpine', b'source')
                    self.assertEqual(set(json.loads(output.getvalue())), {'port', 'digest'})
                commands = [call.args for call in run.call_args_list]
                self.assertIn('--network=none', commands[0])
                self.assertIn(('rm', '-f', firewall), commands)
                self.assertIn(('image', 'rm', '--no-prune', image), commands)
                self.assertEqual(commands[-1], ('rm', '-f', builder))
                created = [command for command in commands if command[0] == 'create']
                self.assertIn('--publish=127.0.0.1:3001:3001', created[1])
                if failure != 'port':
                    self.assertIn('--network=container:' + firewall, created[2])
                    self.assertIn('--user=65534:65534', created[2])
                    self.assertIn(('rm', '-f', client), commands)

    def test_firewall_requires_cleanup_receipt_and_explicit_mode(self):
        with patch.object(windows, 'inspect_windows', return_value={'next': 'manual_validation', 'deployment': False}), \
                patch.object(windows, 'alpine_payload', return_value=b'image'), \
                patch.object(windows, 'firewall_payload', return_value=b'payload'), \
                patch.object(windows, 'query', return_value=self.running), \
                patch.object(windows, 'published_trial', side_effect=['', 'isolated_and_removed']) as trial:
            with self.assertRaises(ValueError):
                windows.container_trial({}, firewall=True)
            report = windows.container_trial({}, firewall=True)
            self.assertTrue(report['firewall'] and report['loopback'] and report['cleaned'])
            self.assertFalse(report['deployment'])
            self.assertEqual(trial.call_args.args[1][-5], '--firewall')

    def test_guest_container_trial_refuses_damage_foreign_images_and_unsafe_runtime(self):
        payload = b'fixture'
        image = windows.offline.IMAGES['alpine'][1]
        tag = 'agent-harbor/trial:' + 'a' * 32
        args = (tag, hashlib.sha256(payload).hexdigest(), image, windows.offline.MANIFESTS['alpine'])
        status = 'Uid: 65534 65534 65534 65534\nNoNewPrivs: 1\nSeccomp: 2\nCapEff: 0\nCapBnd: 0'
        with patch.object(guest, 'docker') as docker:
            with self.assertRaises(ValueError):
                guest.container_trial(io.BytesIO(b'damaged'), *args)
            docker.assert_not_called()
            docker.side_effect = ['', 'existing']
            self.assertEqual(guest.container_trial(io.BytesIO(payload), *args), 'engine_not_empty')
            docker.side_effect = ['', '', '', 'unknown']
            with self.assertRaises(ValueError):
                guest.container_trial(io.BytesIO(payload), *args)
            self.assertEqual(docker.call_args.args[:2], ('image', 'inspect'))
            for field in ('Uid', 'NoNewPrivs', 'Seccomp', 'CapEff', 'CapBnd'):
                docker.side_effect = ['', '', '', image, status.replace(field, 'other'), image, '']
                with self.assertRaises(ValueError):
                    guest.container_trial(io.BytesIO(payload), *args)
                self.assertEqual(docker.call_args.args, ('image', 'rm', '--no-prune', tag))
            docker.reset_mock()
            docker.side_effect = ['', '', '', image, status, image, '', '', '']
            self.assertEqual(guest.container_trial(io.BytesIO(payload), *args), 'isolated_and_removed')
            run = docker.call_args_list[4].args
            for option in ('--network=none', '--cap-drop=ALL', '--read-only', '--security-opt=no-new-privileges',
                           '--pull=never', '--rm', '--user=65534:65534', image):
                self.assertIn(option, run)
            docker.side_effect = ['', '', '', image, status, image, '', '', 'leftover']
            with self.assertRaises(ValueError):
                guest.container_trial(io.BytesIO(payload), *args)

    def test_loopback_real_socket_and_listener_cleanup(self):
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
            with self.assertRaises(OSError):
                guest.loopback_trial(port)
        command = [sys.executable, '-B', '-c', f'import wsl_guest_probe; wsl_guest_probe.loopback_trial({port})']
        with subprocess.Popen(command, cwd=ROOT / 'tools', stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as process:
            windows.verify_loopback(process, port)
            self.assertEqual(process.returncode, 0)
        with socket.socket() as client:
            client.settimeout(2)
            self.assertNotEqual(client.connect_ex(('127.0.0.1', port)), 0)

    def test_loopback_rejects_redirect_and_unrelated_service(self):
        process = MagicMock()
        ready = {'port': 3001, 'digest': hashlib.sha256(b'x' * 32).hexdigest()}
        with patch.object(windows.socket, 'create_connection') as connect:
            for message in (b'', b'{}', json.dumps(ready | {'port': 3002}), json.dumps(ready | {'host': '192.0.2.1'})):
                process.stdout.readline.return_value = message
                with self.assertRaises(ValueError):
                    windows.verify_loopback(process)
            connect.assert_not_called()
            process.stdout.readline.return_value = json.dumps(ready)
            for response in ([b''], [b'y' * 32], [b'x' * 10, b'x' * 22]):
                connect.return_value.recv.side_effect = response
                process.wait.return_value = int(len(response) == 2)
                with self.assertRaises(ValueError):
                    windows.verify_loopback(process)
                connect.assert_called_with(('127.0.0.1', 3001), timeout=2)
                connect.return_value.sendall.assert_not_called()

    def test_loopback_rechecks_running_guest_and_redacts_failure(self):
        with patch.object(windows, 'inspect_windows', return_value={'next': 'stop'}) as inspect, \
                patch.object(windows, 'query', return_value=b'') as query, patch.object(subprocess, 'Popen') as launch:
            self.assertFalse(windows.loopback_trial()['ok'])
            inspect.assert_called_once_with(engine=True)
            query.assert_not_called()
            inspect.return_value = {'next': 'manual_validation', 'deployment': False}
            self.assertFalse(windows.loopback_trial()['ok'])
            launch.assert_not_called()
            query.return_value = self.running
            process = launch.return_value.__enter__.return_value
            process.poll.return_value = None
            with patch.object(windows, 'verify_loopback', side_effect=TimeoutError('private-name')):
                result = windows.loopback_trial()
            process.terminate.assert_called_once()
            self.assertNotIn('private-name', json.dumps(result))
            self.assertEqual(result['error'], 'loopback_unconfirmed')
            self.assertEqual(launch.call_args.args[0][-1], '--loopback')
            self.assertEqual(launch.call_args.args[0][1:5], ['--distribution', windows.DISTRO, '--cd', '/'])
            with patch.object(windows, 'verify_loopback'):
                process.poll.return_value = 0
                result = windows.loopback_trial()
            self.assertTrue(result['ok'] and result['loopback'])
            self.assertFalse(result['deployment'])
            dashboard = runpy.run_path(str(ROOT / 'tools/windows_dashboard.pyw'))
            self.assertIn('temporary listener has ended', dashboard['summary'](result))

    def test_download_resume_refusal_is_redacted(self):
        with patch.object(sys, 'argv', ['windows_workspace.py', 'download', '--folder', 'private-name', '--confirm']), \
                patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(3, ['private-name'])), \
                patch.object(sys, 'stdout', io.StringIO()) as output:
            self.assertEqual(windows.main(), 1)
            self.assertEqual(json.loads(output.getvalue()), {'ok': False, 'error': 'resume_refused', 'deployment': False})

    def test_guest_image_checks_before_registration(self):
        binary = b'\x7fELF\x02\x01' + bytes(12) + b'\x3e\x00'
        settings = (b'[boot]\nsystemd=true\n[user]\ndefault=lab\n[automount]\nenabled=false\nmountFsTab=false\n'
                    b'[interop]\nenabled=false\nappendWindowsPath=false\n')
        files = {'etc/wsl.conf': settings, 'etc/passwd': b'lab:x:1000:1000::/home/lab:/bin/bash\n',
                 'usr/lib/os-release': b'ID=ubuntu\nVERSION_ID="24.04"\n', 'usr/bin/docker': binary,
                 'usr/bin/python3.12': binary, 'usr/bin/curl': binary, 'usr/lib/systemd/systemd': binary}
        with tempfile.TemporaryDirectory() as temp, patch.object(windows, 'query') as query, \
                patch.object(windows.shutil, 'disk_usage', return_value=Mock(free=20 * 1024**3)):
            parent = Path(temp).resolve()
            image = parent / 'rootfs.tar'
            def build(changes):
                with tarfile.open(image, 'w') as archive:
                    for name, data in (files | changes).items():
                        entry = tarfile.TarInfo(name)
                        entry.size = len(data)
                        entry.mode = 0o755
                        archive.addfile(entry, io.BytesIO(data))
                return hashlib.sha256(image.read_bytes()).hexdigest()

            for change in ({'etc/wsl.conf': settings.replace(b'enabled=false', b'enabled=true')},
                           {'usr/bin/docker': b'wrong'}, {'etc/passwd': b'lab:x:0:0::/home/lab:/bin/bash'},
                           {'../unexpected': b'bad'}):
                self.assertEqual(windows.import_guest(image, build(change), parent)['error'], 'image_unconfirmed')
            digest = build({})
            self.assertFalse(windows.import_guest(image, '0' * 64, parent)['attempted'])
            query.assert_not_called()
            query.return_value = self.running.lower()
            self.assertEqual(windows.import_guest(image, digest, parent)['error'], 'distro_exists')
            query.side_effect = [b'private-name', b'', self.inventory]
            report = windows.import_guest(image, digest, parent)
            self.assertTrue(report['registered'])
            self.assertNotIn('private-name', json.dumps(report))
            command = query.call_args_list[-2].args
            self.assertEqual(command[1:4], ('--import', windows.DISTRO, str(parent / windows.DISTRO)))
            self.assertEqual(command[-2:], ('--version', '2'))
            self.assertNotEqual(Path(command[4]), image)
            self.assertFalse(Path(command[4]).exists())
            self.assertEqual(windows.import_guest(image, digest, parent)['error'], 'import_directory')
            self.assertEqual(hashlib.sha256(image.read_bytes()).hexdigest(), digest)

    def test_cli_requires_consent_before_effects(self):
        for action in ('import-guest', 'prepare-guest', 'probe', 'engine', 'download', 'trial', 'loopback', 'container', 'firewall', 'egress-lab', 'desktop', 'create', 'resume'):
            with patch.object(sys, 'argv', ['windows_workspace.py', action]), patch.object(sys, 'stderr'), \
                    patch.object(subprocess, 'run') as run, self.assertRaises(SystemExit) as error:
                windows.main()
            self.assertEqual(error.exception.code, 2)
            run.assert_not_called()

    def test_dashboard_maps_only_known_fields(self):
        dashboard = runpy.run_path(str(ROOT / 'tools/windows_dashboard.pyw'))
        self.assertEqual(set(dashboard['LABELS']), windows.CHECKS)
        self.assertEqual(set(dashboard['ENGINE_LABELS']), windows.ENGINE_CHECKS)
        self.assertNotIn('private-name', dashboard['summary']({'error': 'private-name'}))
        self.assertIn('not confirmed', dashboard['summary']({'container': True, 'ok': True}))
        self.assertIn('lists confirmed empty', dashboard['summary']({'container': True, 'ok': True, 'cleaned': True}))
        self.assertIn('no shared mounts seen', dashboard['summary']({'checks': self.checks | {'no_shared_mounts_seen': False}}))
        receipt = dict(phases=guest.PHASES, cleaned=True)
        self.assertIn('Seven-stage', dashboard['summary']({'ok': True, 'egress_lab': receipt}))
        self.assertIn('not confirmed', dashboard['summary']({'ok': True, 'egress_lab': receipt | {'cleaned': False}}))
        self.assertIn('not confirmed', dashboard['summary']({'ok': True, 'desktop_trial': {'desktop': True}}))
        for state, label in [('window', 'proxy policy'), ('awaiting_consent', 'terms were not accepted'), ('unknown', 'not confirmed')]:
            receipt = dict(desktop=True, cleaned=True, chrome=state)
            self.assertIn(label, dashboard['summary']({'ok': True, 'desktop_trial': receipt}))
        if sys.platform == 'win32':
            self.assertEqual(dashboard['run'](smoke=True), 22)
