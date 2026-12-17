import argparse
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import mac_dashboard as dashboard
import mac_workspace as mac


class Dashboard(unittest.TestCase):
    def test_tool_preparation_is_only_for_missing_tools_on_first_use(self):
        report = dashboard.snapshot('absent') | {'blockers': ['docker_missing']}
        self.assertIn('prepare-tools', dashboard.actions(report))
        for change in ({'busy': True}, {'vm': 'stopped'}, {'vm': 'unverified'}, {'blockers': []},
                       {'blockers': ['docker_missing', 'colima_incompatible']}, {'blockers': ['ssh_missing']}):
            self.assertNotIn('prepare-tools', dashboard.actions(report | change))
        with patch.object(dashboard, 'BREW', Path('/nonexistent/brew')), patch.object(subprocess, 'run') as run:
            self.assertEqual(dashboard.prepare_tools(report, ROOT), 'manual')
            run.assert_not_called()

    def test_tool_install_requires_two_approvals_and_unchanged_plan(self):
        report = dashboard.snapshot('absent') | {'blockers': ['docker_missing', 'colima_missing']}
        def metadata(colima='0.10.3', docker='29.8.1', installed=None, tap='homebrew/core'):
            return json.dumps({'formulae': [dict(name=name, versions=dict(stable=version), tap=tap, installed=installed or [])
                                            for name, version in [('docker', docker), ('colima', colima)]]}).encode()

        with tempfile.TemporaryDirectory() as directory, patch.object(dashboard, 'BREW', Path(sys.executable)), \
                patch.object(dashboard, 'progress'), patch.object(dashboard.probe_host, 'mac_experiment', return_value=report), \
                patch.object(dashboard, 'confirm_tools') as confirm, patch.object(dashboard, 'run_brew') as brew:
            state = Path(directory) / 'new'
            for approvals, replies, result in [([False], [], None), ([True, False], [metadata()], None),
                    ([True], [metadata(colima='0.10.30')], 'incompatible'),
                    ([True, True], [metadata(), metadata(docker='30.0.0')], 'changed'),
                    ([True, True], [metadata(), metadata(), None], 'finished')]:
                confirm.reset_mock()
                brew.reset_mock()
                confirm.side_effect = approvals
                brew.side_effect = replies
                self.assertEqual(dashboard.prepare_tools(report, state), result)
                self.assertEqual(brew.call_count, len(replies))
                self.assertEqual([call.args[0] for call in confirm.call_args_list], ['query', 'install'][:len(approvals)])
                if result == 'finished':
                    brew.assert_called_with(['install', '--formula', 'colima', 'docker'], 1800)
                    confirm.assert_called_with('install', 'colima 0.10.3、docker 29.8.1')
                else:
                    self.assertTrue(all(call.args[0][0] == 'info' for call in brew.call_args_list))
            for reply in (metadata(installed=[{'version': 'old'}]), metadata(tap='other/tap'), metadata(docker='private')):
                confirm.side_effect = [True]
                brew.side_effect = [reply]
                with self.assertRaises(ValueError):
                    dashboard.prepare_tools(report, state)
            self.assertFalse(state.exists())

    def test_tool_failure_refreshes_without_leaking_process_output_or_creating_vm(self):
        blocked = dashboard.snapshot('absent') | {'blockers': ['docker_missing']}
        execute = Mock(side_effect=[blocked, blocked.copy()])
        with patch.object(dashboard, 'choose', side_effect=['prepare-tools', 'close']) as choose, \
                patch.object(dashboard, 'prepare_tools', side_effect=subprocess.TimeoutExpired('private', 30)):
            dashboard.manage(argparse.Namespace(state_dir=ROOT), execute, mac.Error)
        self.assertEqual(choose.call_args.args[0]['tools_result'], 'unconfirmed')
        self.assertNotIn('private', repr(choose.call_args))
        self.assertEqual([call.args[0].action for call in execute.call_args_list], ['diagnose', 'diagnose'])

    def test_resume_needs_explicit_selection_and_matching_idle_workspace(self):
        report = dashboard.snapshot('running') | {'installation': 'interrupted'}
        self.assertEqual(dashboard.actions(report), ['refresh', 'copy', 'resume'])
        self.assertEqual(dashboard.actions(report | {'busy': True}), ['refresh', 'copy'])
        self.assertEqual(dashboard.actions(report | {'installation': 'version_mismatch'}), ['refresh', 'copy'])
        execute = Mock(side_effect=[report, mac.Error('private'), report.copy()])
        with patch.object(dashboard, 'choose', side_effect=['resume', 'close']) as choose:
            dashboard.manage(argparse.Namespace(), execute, mac.Error)
        self.assertEqual([call.args[0].action for call in execute.call_args_list], ['diagnose', 'resume', 'diagnose'])
        self.assertTrue(choose.call_args.args[0]['resume_failed'])
        self.assertNotIn('private', repr(choose.call_args))

    def test_bundle_actions_are_explicit_and_keep_path_private(self):
        report = dashboard.snapshot('absent')
        self.assertIn('verify-bundle', dashboard.actions(report))
        blocked = report | {'blockers': ['docker_missing']}
        self.assertNotIn('open', dashboard.actions(blocked))
        self.assertIn('verify-bundle', dashboard.actions(blocked))
        self.assertNotIn('download-bundle', dashboard.actions(dashboard.snapshot('stopped')))
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            args = argparse.Namespace(state_dir=folder / 'state')
            execute = Mock(side_effect=[report, dashboard.snapshot('absent'), None, dashboard.snapshot('running')])
            with patch.object(dashboard, 'choose', side_effect=['verify-bundle', 'copy', 'open', 'close']), \
                    patch.object(dashboard, 'prepare_files', return_value=folder) as prepare, \
                    patch.object(subprocess, 'run') as copy:
                dashboard.manage(args, execute, mac.Error)
            prepare.assert_called_once_with('verify-bundle', args.state_dir)
            self.assertEqual(execute.call_args_list[2].args[0].prepared, folder)
            data = copy.call_args.kwargs['input']
            self.assertNotIn(str(folder).encode(), data)
            self.assertEqual(json.loads(data)['bundle'], 'verified')

    def test_restore_selection_is_private_and_excludes_existing_workspaces(self):
        report = dashboard.snapshot('absent')
        self.assertIn('restore-backup', dashboard.actions(report))
        for change in ({'vm': 'stopped'}, {'vm': 'running'}, {'busy': True}, {'blockers': ['docker_missing']}):
            self.assertNotIn('restore-backup', dashboard.actions(report | change))
        pending = dashboard.snapshot('running') | {'installation': 'restore_pending'}
        self.assertEqual(dashboard.actions(pending), ['refresh', 'copy', 'restore-backup'])
        execute = Mock(side_effect=[report, 'ready', dashboard.snapshot('running')])
        archive = Path('/private/synthetic.tar')
        folder = Path('/private/bundle')
        with patch.object(dashboard, 'choose', side_effect=['restore-backup', 'restore-backup', 'copy', 'close']), \
                patch.object(dashboard, 'select_folder', side_effect=[None, archive, folder]), patch.object(subprocess, 'run') as copy:
            dashboard.manage(argparse.Namespace(), execute, mac.Error)
        restore = execute.call_args_list[1].args[0]
        self.assertEqual((restore.archive, restore.offline, restore.retry, restore.managed), (archive, folder, False, True))
        diagnostic = copy.call_args.kwargs['input']
        self.assertNotIn(b'/private', diagnostic)
        self.assertEqual(json.loads(diagnostic)['restore_result'], 'ready')

    def test_bundle_selection_cancel_and_lock(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(dashboard, 'progress'), \
                patch.object(subprocess, 'run') as run, patch.object(dashboard.bundle_check, 'verified_files') as check:
            folder = Path(temp).resolve()
            state = folder / 'state'
            run.return_value.stdout = b'null'
            self.assertIsNone(dashboard.prepare_files('download-bundle', state))
            self.assertEqual(run.call_count, 1)
            check.assert_not_called()
            run.return_value.stdout = json.dumps(str(folder))
            self.assertEqual(dashboard.prepare_files('verify-bundle', state), folder)
            self.assertEqual(run.call_count, 2)
            check.assert_called_once_with(folder, 'arm64', 'desktop')
            run.side_effect = [run.return_value, Mock(stdout='cancel')]
            self.assertIsNone(dashboard.prepare_files('download-bundle', state))
            self.assertEqual(run.call_args.args[0][-3], 'download-plan')
            self.assertIn('Estimated download', run.call_args.args[0][-2])
            self.assertNotIn(str(folder), run.call_args.args[0][-2])
            run.side_effect = [run.return_value, Mock(stdout='download'), None]
            self.assertEqual(dashboard.prepare_files('download-bundle', state), folder)
            self.assertEqual(run.call_args.args[0][-4:], ['--arch', 'arm64', '--with-claude', str(folder)])
            check.assert_called_with(folder, 'arm64', 'desktop')
            self.assertFalse(state.exists())
            run.side_effect = [run.return_value, Mock(stdout='download'), subprocess.CalledProcessError(3, ['fetch_images.py'])]
            with self.assertRaises(dashboard.bundle_check.InvalidBundle) as failure:
                dashboard.prepare_files('download-bundle', state)
            self.assertEqual(failure.exception.component, 'resume_refused')

    def test_connected_window_services_private_pipe_and_exits_on_eof(self):
        original = subprocess.Popen
        report = dashboard.snapshot('running', True)
        for eof in (True, False):
            reader, writer = os.pipe()
            with ExitStack() as stack:
                source = stack.enter_context(os.fdopen(reader, 'rb', buffering=0))
                target = stack.enter_context(os.fdopen(writer, 'wb', buffering=0))
                if eof:
                    target.close()
                else:
                    target.write(b'unlock ' + b'a' * 32 + b'\n')
                panel = Mock(stdout=source, stdin=io.BytesIO())
                session = mac.DesktopSession(panel, 33093, 'expected', False)
                def launch(command, **kwargs):
                    self.assertNotIn('open', command)
                    self.assertNotIn('reopen', command)
                    self.assertNotIn('stop', command)
                    self.assertEqual(command[-1], 'disconnect')
                    script = 'import time; time.sleep(5)' if eof else 'print("refresh")'
                    return original([sys.executable, '-c', script], **kwargs)
                with patch.object(subprocess, 'Popen', side_effect=launch), \
                        patch.object(mac, 'keyring_reply', return_value=b'private\n'):
                    self.assertEqual(dashboard.choose(report, session), 'ended' if eof else 'refresh')
                self.assertEqual(panel.stdin.getvalue(), b'' if eof else b'private\n')

    def test_disconnect_must_wait_for_panel_and_preserve_keyring_pipe(self):
        panel = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b'busy\nunlock ' + b'a' * 32 + b'\n'))
        session = mac.DesktopSession(panel, 33093, 'certificate', False)
        self.assertFalse(session.disconnect())
        with patch.object(mac, 'keyring_reply', return_value=b'private-reply\n') as reply:
            self.assertTrue(session.disconnect())
            reply.assert_called_once_with(b'unlock ' + b'a' * 32 + b'\n')
        self.assertEqual(panel.stdin.getvalue(), b'stop\nstop\nprivate-reply\n')
        panel.terminate.assert_not_called()

    def test_reopen_revalidates_certificate_and_liveness(self):
        panel = Mock()
        panel.poll.return_value = None
        session = mac.DesktopSession(panel, 34567, 'expected', True)
        with patch.object(mac, 'local_certificate', side_effect=['wrong', 'expected', 'expected']), \
                patch.object(subprocess, 'run') as run:
            self.assertFalse(session.reopen())
            self.assertTrue(session.reopen())
            panel.poll.side_effect = [None, 1]
            self.assertFalse(session.reopen())
            session.browser = False
            self.assertFalse(session.reopen())
            run.assert_called_once_with(['/usr/bin/open', 'https://127.0.0.1:34567/'], check=True, timeout=10)

    def test_isolated_viewer_requires_browser_opt_in(self):
        panel = Mock()
        session = mac.DesktopSession(panel, 34567, 'expected', False)
        with patch.object(mac.desktop_viewer, 'launch', return_value=True) as launch:
            self.assertFalse(session.reopen(isolated=True))
            launch.assert_not_called()
            session.browser = True
            self.assertTrue(session.reopen(isolated=True))
            launch.assert_called_once_with(34567, 'expected', panel)

    def test_managed_open_returns_to_dashboard_and_never_auto_stops(self):
        args = argparse.Namespace(action='dashboard')
        execute = Mock(return_value=dashboard.snapshot('stopped'))
        with patch.object(dashboard, 'choose', side_effect=['open', 'close']):
            dashboard.manage(args, execute, mac.Error)
        calls = [call.args[0] for call in execute.call_args_list]
        self.assertEqual([item.action for item in calls], ['diagnose', 'open', 'diagnose'])
        self.assertTrue(calls[1].managed and calls[1].setup_dialog)
        session = Mock()
        session.disconnect.side_effect = [False, True]
        execute = Mock(side_effect=[dashboard.snapshot('running', True), dashboard.snapshot('running', True)])
        with patch.object(dashboard, 'choose', side_effect=['disconnect', 'disconnect']) as choose:
            dashboard.manage(args, execute, mac.Error, session)
            self.assertTrue(choose.call_args.args[0]['disconnect_refused'])
        self.assertEqual([call.args[0].action for call in execute.call_args_list], ['diagnose', 'diagnose'])

    def setUp(self):
        self.probe = Mock(return_value=True)
        self.status = dict(command='status', ok=True, services=dict.fromkeys(mac.harbor.SERVICES, 'running'),
                           native_sessions=[], native_apps={'chrome': {'state': 'absent'}, 'claude': {'state': 'absent'}})

    def test_open_failure_drops_stale_state_and_requires_manual_refresh(self):
        for failure, reason in [(mac.OpenError('certificate', 'private'), 'certificate'),
                                (mac.OpenError('firewall', 'private'), 'firewall'),
                                (subprocess.TimeoutExpired('private', 10), 'timeout'),
                                (mac.Error('private'), 'unconfirmed')]:
            old = dashboard.snapshot('running', False, self.status, self.probe) | {'egress': 'passed'}
            execute = Mock(side_effect=[old, failure, dashboard.snapshot('stopped')])
            with patch.object(dashboard, 'choose', side_effect=['open', 'copy', 'refresh', 'close']) as choose, \
                    patch.object(subprocess, 'run') as copy:
                dashboard.manage(argparse.Namespace(), execute, mac.Error)
            report = json.loads(copy.call_args.kwargs['input'])
            self.assertEqual(report['open_failure'], reason)
            self.assertEqual(report['egress'], 'unchecked')
            self.assertNotIn('private', json.dumps(report))
            self.assertEqual(dashboard.actions(report), ['refresh', 'copy'])
            self.assertNotIn('open_failure', choose.call_args.args[0])
            self.assertEqual([call.args[0].action for call in execute.call_args_list], ['diagnose', 'open', 'diagnose'])

    def test_services_are_not_readiness_or_egress(self):
        self.probe.return_value = False
        report = dashboard.snapshot('running', True, self.status, self.probe)
        self.assertEqual(report['desktop'], 'failed')
        self.assertEqual(report['egress'], 'unchecked')
        self.assertEqual(report['login'], 'unknown')
        self.assertEqual(dashboard.actions(report), ['refresh', 'copy'])
        self.status['services'].pop('firewall')
        self.assertEqual(dashboard.snapshot('running', False, self.status, self.probe)['services'], 'unverified')
        self.probe.assert_called_once_with()
        for state in ('absent', 'stopped', 'unverified'):
            options = dashboard.actions(dashboard.snapshot(state))
            self.assertEqual('open' in options, state != 'unverified')
            self.assertNotIn('check-egress', options)

    def test_link_permission_is_scoped_to_one_idle_desktop_open(self):
        report = dashboard.snapshot('running', False, self.status, self.probe) | {'egress_change': 'none'}
        self.assertIn('open-links', dashboard.actions(report))
        for change in ({'busy': True}, {'desktop': 'failed'}, {'egress_change': 'pending'}, {'chrome': 'ready'}):
            self.assertNotIn('open-links', dashboard.actions(report | change))
        args = argparse.Namespace(allow_links=False)
        execute = Mock(side_effect=[report, None, report, None, report])
        with patch.object(dashboard, 'choose', side_effect=['open-links', 'open', 'close']):
            dashboard.manage(args, execute, mac.Error)
        opens = [call.args[0] for call in execute.call_args_list if call.args[0].action == 'open']
        self.assertEqual([opening.allow_links for opening in opens], [True, False])
        self.assertFalse(args.allow_links)

    def test_allowlist_and_app_proofs(self):
        secret = '192.0.2.10 example.invalid /Users/private cookie'
        self.status['profile'] = secret
        self.status['native_sessions'] = ['harbor-native-chrome', 'harbor-native-claude']
        checks = dict(window=True, renderer_isolation=True, desktop_ready=True, keyring_unlocked=True)
        self.status['native_apps'] = dict(chrome=dict(state='awaiting_consent', first_run=True, checks=checks),
                                          claude=dict(state='ready', passed=True, checks=checks, path=secret))
        report = dashboard.snapshot('running', False, self.status, self.probe)
        self.assertNotIn(secret, json.dumps(report))
        self.assertEqual(report['chrome'], 'awaiting_consent')
        self.assertEqual(report['claude'], 'ready')
        self.assertNotIn('stop', dashboard.actions(report))
        for key in checks:
            checks[key] = 1
            self.assertEqual(dashboard.snapshot('running', False, self.status, self.probe)['claude'], 'unverified')
            checks[key] = True
        self.status['native_apps']['chrome']['state'] = secret
        self.assertEqual(dashboard.snapshot('running', False, self.status, self.probe)['chrome'], 'unverified')

    def test_failure_reasons_redacted_and_hidden_for_active_sessions(self):
        self.status['last_failures'] = {'chrome': 'package', 'claude': 'private.example', 'other': 'private'}
        report = dashboard.snapshot('running', False, self.status, self.probe)
        self.assertEqual(report['last_failures'], {'chrome': 'package'})
        self.assertNotIn('private', json.dumps(report))
        self.status['native_sessions'] = ['harbor-native-chrome']
        self.status['last_failures']['claude'] = ['unexpected']
        self.assertNotIn('last_failures', dashboard.snapshot('running', True, self.status, self.probe))

    def test_all_services_stopped_is_distinct_from_partial_failure(self):
        self.status['services'] = dict.fromkeys(mac.harbor.SERVICES, 'exited')
        report = dashboard.snapshot('running', False, self.status, self.probe)
        self.assertEqual(report['services'], 'stopped')
        self.assertEqual(report['desktop'], 'unchecked')
        self.assertIn('open', dashboard.actions(report))
        self.assertIn('stop', dashboard.actions(report))
        self.assertNotIn('resources', dashboard.actions(report))
        self.status['services']['webtop'] = 'running'
        self.assertEqual(dashboard.snapshot('running', False, self.status, self.probe)['services'], 'incomplete')
        self.probe.assert_not_called()

    def test_backup_needs_idle_workspace_and_explicit_destination(self):
        report = dashboard.snapshot('running', False, self.status, self.probe) | {'egress_change': 'none'}
        self.assertIn('backup', dashboard.actions(report))
        for change in ({'busy': True}, {'egress_change': 'pending'}, {'chrome': 'ready'}, {'claude': 'unverified'}):
            self.assertNotIn('backup', dashboard.actions(report | change))
        execute = Mock(side_effect=[report, True, report.copy()])
        destination = Path('/private/synthetic')
        with patch.object(dashboard, 'choose', side_effect=['backup', 'backup', 'copy', 'close']), \
                patch.object(dashboard, 'select_folder', side_effect=[None, destination]), \
                patch.object(subprocess, 'run') as copy:
            dashboard.manage(argparse.Namespace(), execute, mac.Error)
        self.assertEqual([call.args[0].action for call in execute.call_args_list], ['diagnose', 'backup', 'diagnose'])
        request = execute.call_args_list[1].args[0]
        self.assertTrue(request.managed)
        self.assertEqual(request.destination, destination)
        diagnostic = copy.call_args.kwargs['input']
        self.assertNotIn(b'synthetic', diagnostic)
        self.assertEqual(json.loads(diagnostic)['backup'], 'verified')

    def test_offline_check_without_workspace_and_private_selection(self):
        report = dashboard.snapshot('absent', False, self.status, self.probe)
        self.assertIn('check-backup', dashboard.actions(report))
        execute = Mock(return_value=report)
        archive = Path('/private/synthetic.tar')
        with patch.object(dashboard, 'choose', side_effect=['check-backup', 'check-backup', 'copy', 'close']), \
                patch.object(dashboard, 'select_folder', side_effect=[None, archive]), \
                patch.object(dashboard, 'progress'), patch.object(subprocess, 'run') as copy, \
                patch.object(dashboard.private_check, 'check', return_value='verified') as check:
            dashboard.manage(argparse.Namespace(), execute, mac.Error)
        check.assert_called_once_with(ROOT, archive)
        execute.assert_called_once()
        self.assertEqual(execute.call_args.args[0].action, 'diagnose')
        diagnostic = copy.call_args.kwargs['input']
        self.assertNotIn(b'synthetic', diagnostic)
        self.assertEqual(json.loads(diagnostic)['backup_check'], 'verified')

    def resource_output(self):
        containers = {name: name for name in (*mac.harbor.SERVICES, 'chrome')}
        rows = '\n'.join(name + '\t2.5%\t64MiB / 4GiB' for name in containers)
        summary = mac.harbor.resources.parse(rows, containers)
        summary['host'] = {'memory_bytes': 768 * 2**20}
        for name, metrics in summary.items():
            summary[name] = {key: dict(median=value, peak=value) for key, value in metrics.items()}
        return dict(command='resources', ok=True, native_sessions=['harbor-native-chrome'], private='private',
                    resources=dict(samples=3, summary=summary))

    def test_resources_are_on_demand_and_not_copied(self):
        ready = dashboard.snapshot('running', True, self.status, self.probe)
        self.assertIn('resources', dashboard.actions(ready))
        self.assertNotIn('resources', dashboard.actions(dashboard.snapshot('stopped')))
        execute = Mock(side_effect=[ready, json.dumps(self.resource_output()), mac.Error('private'),
                                    dashboard.snapshot('stopped')])
        seen = []
        actions = iter(['resources', 'copy', 'resources', 'refresh', 'close'])
        def choose(report, session):
            seen.append(report.copy())
            return next(actions)
        with patch.object(dashboard, 'choose', side_effect=choose), patch.object(subprocess, 'run') as copy:
            dashboard.manage(argparse.Namespace(), execute, mac.Error, Mock())
        self.assertEqual([call.args[0].action for call in execute.call_args_list],
                         ['diagnose', 'resources', 'resources', 'diagnose'])
        self.assertTrue(execute.call_args_list[1].args[0].managed)
        self.assertEqual(seen[1]['resources'], {'host': {'mib': 768}, 'chrome': {'mib': 64, 'cpu': 2.5},
                         'workspace': {'mib': 256, 'peak_mib': 256, 'cpu': 10.0}})
        self.assertNotIn('resources', json.loads(copy.call_args.kwargs['input']))
        self.assertEqual(seen[3]['resources'], 'failed')
        self.assertNotIn('resources', seen[-1])
        self.assertNotIn('private', repr(seen))

    def test_resources_reject_incomplete_or_unsafe_metrics(self):
        for value in (True, -1, float('nan'), float('inf'), 'private', 2**60):
            output = self.resource_output()
            output['resources']['summary']['workspace']['cpu_percent']['median'] = value
            with self.assertRaises(ValueError):
                dashboard.resource_snapshot(json.dumps(output))
        output = self.resource_output()
        output['native_sessions'] = []
        with self.assertRaises(ValueError):
            dashboard.resource_snapshot(json.dumps(output))

    def test_egress_is_explicit_and_not_cached(self):
        for result, expected, detail in (('matched', 'passed', 'matched'), ('unspecified', 'passed', 'unspecified'),
                                         (None, 'failed', 'unconfirmed'), (mac.Error('private'), 'failed', 'unconfirmed'),
                                         (mac.EgressError('private', 'private'), 'failed', 'unconfirmed'),
                                         (mac.EgressError('proxy', 'private'), 'failed', 'proxy')):
            execute = Mock(side_effect=[dashboard.snapshot('running', True, self.status, self.probe), result,
                                        dashboard.snapshot('stopped')])
            with patch.object(dashboard, 'choose', side_effect=['check-egress', 'copy', 'refresh', 'close']) as choose, \
                    patch.object(subprocess, 'run') as run:
                dashboard.manage(argparse.Namespace(), execute, mac.Error)
                self.assertEqual([call.args[0].action for call in execute.call_args_list],
                                 ['diagnose', 'check-egress', 'diagnose'])
                copied = run.call_args.kwargs['input']
                self.assertNotIn(b'private', copied)
                self.assertEqual(json.loads(copied)['egress'], expected)
                self.assertEqual(json.loads(copied).get('egress_detail'), detail)
                self.assertEqual(choose.call_args.args[0]['egress'], 'unchecked')
                self.assertNotIn('egress_detail', choose.call_args.args[0])

    def test_local_probe_requires_both_results(self):
        workspace = mac.Workspace(Path('/tmp/synthetic'), 'harbor-abcdef012345')
        for mode, ready, expected in [('local', True, True), ('egress', True, False), ('local', 1, False)]:
            output = json.dumps(dict(mode=mode, ok=True)) + '\n' + json.dumps(dict(desktop_ready=ready))
            with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output)) as run:
                self.assertIs(workspace.local_probe(), expected)
                self.assertIn('--local', run.call_args.args[0][-1])

    @unittest.skipUnless(sys.platform == 'darwin', 'Requires AppKit')
    def test_window_offscreen(self):
        script = (ROOT / 'mac/Dashboard.js').read_text()
        report = dashboard.snapshot('running', False, self.status, self.probe)
        report['resources'] = dashboard.resource_snapshot(json.dumps(self.resource_output()))
        probe = '''function run(args) {
            const form = dashboard(JSON.parse(args[0]), args.slice(1));
            const report = JSON.parse(args[0]);
            if (!guidance({open_failure: 'certificate'}).includes('certificate')) throw Error('certificate');
            if (!guidance({blockers: ['colima_incompatible']}).includes('0.10.3')) throw Error('version');
            if (!guidance({tools_result: 'incompatible'}).includes('nothing was installed')) throw Error('incompatible');
            if (ObjC.unwrap(toolsPlan('query', 'docker').buttons.firstObject.title) !== 'Cancel') throw Error('query');
            if (ObjC.unwrap(toolsPlan('install', 'docker').buttons.lastObject.title) !== 'Agree and install') throw Error('install');
            report.egress = 'failed';
            for (const [reason, hint] of [['local', 'public test was skipped'], ['direct', 'blocks direct'], ['proxy', 'tunneled DNS'], ['mismatch', 'does not match']]) {
                report.egress_detail = reason;
                if (!guidance(report).includes(hint)) throw Error(reason);
            }
            report.egress = 'passed';
            report.egress_detail = 'unspecified';
            if (!ObjC.unwrap(dashboard(report, args.slice(1)).alert.informativeText).includes('address not checked')) throw Error('expected IP');
            if (!progress('create').accessoryView.isKindOfClass($.NSProgressIndicator)) throw Error('progress');
            if (ObjC.unwrap(selectBundle(true).prompt) !== 'Check download size') throw Error('download');
            if (ObjC.unwrap(downloadPlan('test', true).buttons.lastObject.title) !== 'Agree and download') throw Error('consent');
            if (Number(downloadPlan('test', false).buttons.count) !== 1) throw Error('disk');
            if (ObjC.unwrap(selectBundle(false).prompt) !== 'Verify offline') throw Error('verify');
            if (ObjC.unwrap(backupFolder().prompt) !== 'Stop desktop and export') throw Error('backup');
            if (ObjC.unwrap(backupFile().prompt) !== 'Verify offline' || !guidance({backup_check: 'verified'}).includes('Not unpacked')) throw Error('check');
            if (ObjC.unwrap(backupFile(true).prompt) !== 'Choose backup' || ObjC.unwrap(confirmRestore(false).buttons.firstObject.title) !== 'Cancel') throw Error('restore');
            if (!ObjC.unwrap(confirmRestore(true).messageText).includes('Continue') || !guidance({restore_result: 'ready'}).includes('independent egress')) throw Error('retry');
            if (Number(form.menu.numberOfItems) !== 7 || Number(form.menu.indexOfSelectedItem) !== 0) throw Error('menu');
            const connected = dashboard(JSON.parse(args[0]), ['reopen', 'viewer', 'refresh', 'copy', 'disconnect']);
            if (Number(connected.menu.numberOfItems) !== 4 || !ObjC.unwrap(connected.menu.itemAtIndex(1).title).includes('separate Chrome') ||
                ObjC.unwrap(connected.alert.buttons.lastObject.title) !== 'Disconnect') throw Error('connection');
            return ObjC.unwrap(form.alert.informativeText);
        }'''
        result = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', script, '-e', probe,
                                 json.dumps(report), *dashboard.actions(report)], capture_output=True, text=True, timeout=15)
        self.assertIn('Independent egress: not checked', result.stdout, result.stderr)
        self.assertIn('of which Chrome: 64 MiB · CPU 2.5%', result.stdout)
        self.assertIn('Linux guest used: 768 MiB', result.stdout)
