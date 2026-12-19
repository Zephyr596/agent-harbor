import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import change_egress as change
import harbor
import mac_dashboard
import mac_workspace
import snapshot


class ChangeEgress(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / '.harbor').mkdir(mode=0o700)
        (self.root / 'config').mkdir()
        (self.root / 'webtop-data/.local/bin').mkdir(parents=True)
        for name in ('.env.example', 'config/sing-box.template.json', 'config/sing-box.direct.template.json', 'checksums.sha256'):
            shutil.copyfile(ROOT / name, self.root / name)
        self.env = self.root / '.env'
        self.marker = self.root / '.harbor/install'
        self.proxy = self.root / 'config/sing-box.json'
        self.journal = self.root / '.harbor/egress.json'
        self.mock(harbor, 'ROOT', new=self.root)
        self.mock(os, 'getuid', return_value=os.getuid() or 1000)
        self.mock(os, 'getgid', return_value=os.getgid() or 1000)
        self.values = harbor.read_env(self.root / '.env.example') | dict(
            EGRESS_MODE='shadowsocks', EGRESS_SERVER_IP='192.0.2.10', SS_PASSWORD='AAAAAAAAAAAAAAAAAAAAAA==',
            SANDBOX_UID=str(os.getuid()), SANDBOX_GID=str(os.getgid()))
        self.payload = {key: self.values[key] for key in change.FIELDS}
        self.payload.update(EGRESS_SERVER_IP='192.0.2.20', DNS_UPSTREAM_IP='192.0.2.30',
                            SS_PASSWORD='AQEBAQEBAQEBAQEBAQEBAQ==')
        change.replace(self.env, change.encode(self.values))
        change.replace(self.marker, snapshot.fingerprint(self.root))
        change.replace(self.proxy, harbor.validate(self.values))
        self.mock(change.verify, 'integrity', return_value={'files': True})
        self.mock(change.native_session, 'workspace')
        self.mock(change.offline, 'desktop_mounts')
        self.mock(change.offline, 'project_mounts')
        self.start = self.mock(change.offline, 'start_local')
        self.mock(change, 'images', return_value={})
        self.mock(change, 'pinned', return_value={})
        self.mock(change, 'local_ready')
        self.docker = self.mock(harbor, 'docker', side_effect=self.engine)
        self.compose = self.mock(harbor, 'compose', return_value=subprocess.CompletedProcess([], 0, ''))
        self.mock(harbor, 'require_stopped')
        self.inventory = self.mock(harbor, 'inventory', side_effect=[dict.fromkeys(harbor.SERVICES, 'running'), {}] * 3)

    def engine(self, *args):
        return subprocess.CompletedProcess(args, 0, '29.5.2 arm64' if args[0] == 'version' else '')

    def mock(self, target, name, **kwargs):
        replacement = patch.object(target, name, **kwargs)
        self.addCleanup(replacement.stop)
        return replacement.start()

    def test_roundtrip_preserves_non_network_fields(self):
        originals = [path.read_bytes() for path in (self.env, self.proxy, self.marker)]
        change.change(self.payload)
        self.assertEqual(harbor.egress_state(), 'previous')
        self.assertEqual(harbor.configuration()[0], self.values | self.payload)
        self.assertNotIn(self.payload['SS_PASSWORD'], self.journal.read_text())
        self.assertEqual(self.marker.read_text(), snapshot.fingerprint(self.root))
        for path in (self.env, self.proxy, self.marker, self.journal):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        change.change(None)
        self.assertEqual([path.read_bytes() for path in (self.env, self.proxy, self.marker)], originals)
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.start.call_count, 2)

    def test_interrupt_after_env_requires_explicit_restore(self):
        original = change.replace
        def interrupt(path, text):
            if path == self.proxy:
                raise OSError('interrupted')
            original(path, text)
        with patch.object(change, 'replace', side_effect=interrupt), self.assertRaises(OSError):
            change.change(self.payload)
        self.assertEqual(harbor.egress_state(), 'pending')
        with self.assertRaises(ValueError):
            change.change(self.payload)
        self.start.assert_not_called()
        self.inventory.side_effect = [{}, {}]
        change.change(None)
        self.assertEqual(harbor.egress_state(), 'none')
        self.assertEqual(harbor.configuration()[0], self.values)

    def test_invalid_inputs_drift_or_active_application_do_not_stop(self):
        for extra in (dict(SS_PASSWORD='invalid'), dict(EGRESS_SERVER_PORT='53'), dict(SANDBOX_UID='2000')):
            with self.assertRaises((ValueError, harbor.Failure)):
                change.change(self.payload | extra)
        self.docker.side_effect = [self.engine('version'), subprocess.CompletedProcess([], 0, 'harbor-native-chrome')]
        with self.assertRaises(ValueError):
            change.change(self.payload)
        self.docker.side_effect = self.engine
        self.proxy.write_text('changed')
        with self.assertRaises(ValueError):
            change.change(self.payload)
        self.compose.assert_not_called()
        self.assertFalse(self.journal.exists())

    def test_failed_start_and_foreign_state_never_auto_restore(self):
        self.start.side_effect = ValueError('failed')
        with self.assertRaises(ValueError):
            change.change(self.payload)
        self.assertEqual(harbor.egress_state(), 'pending')
        self.marker.write_text('foreign')
        with self.assertRaises(ValueError):
            change.change(None)
        self.assertEqual(self.start.call_count, 1)
        self.assertEqual(self.marker.read_text(), 'foreign')

    def test_mac_transport_never_echoes_proxy_or_inherits_terminal(self):
        workspace = mac_workspace.Workspace(self.root, 'harbor-0123456789ab')
        payload = mac_workspace.egress_payload(self.payload)
        result = subprocess.CompletedProcess([], 1, payload, payload)
        with patch.object(subprocess, 'run', return_value=result) as run, self.assertRaises(mac_workspace.Error) as failure:
            workspace.change_egress(payload)
        self.assertNotIn(self.payload['SS_PASSWORD'], str(failure.exception))
        self.assertEqual(run.call_args.kwargs['input'], payload)
        self.assertNotIn(self.payload['SS_PASSWORD'], repr(run.call_args.args))
        self.assertIn('-T', run.call_args.args[0])
        self.assertTrue(run.call_args.kwargs['capture_output'])

    def test_missing_image_refuses_before_stop(self):
        self.mock(change, 'pinned', side_effect=ValueError('unavailable'))
        with self.assertRaises(ValueError):
            change.change(self.payload)
        self.compose.assert_not_called()
        self.assertFalse(self.journal.exists())

    def test_pending_dashboard_allows_only_recovery(self):
        status = dict(command='status', ok=True, services=dict.fromkeys(harbor.SERVICES, 'running'),
                      native_sessions=[], native_apps={'chrome': {'state': 'absent'}, 'claude': {'state': 'absent'}},
                      egress_change='pending')
        report = mac_dashboard.snapshot('running', False, status, lambda: self.fail('must not probe'))
        self.assertEqual(mac_dashboard.actions(report), ['refresh', 'copy', 'restore-egress'])
        report['busy'] = True
        self.assertEqual(mac_dashboard.actions(report), ['refresh', 'copy'])
        status['egress_change'] = 'previous'
        report = mac_dashboard.snapshot('running', False, status, lambda: True)
        self.assertIn('change-egress', mac_dashboard.actions(report))
        self.assertIn('restore-egress', mac_dashboard.actions(report))
