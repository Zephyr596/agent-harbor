import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import native_session
import offline


class NativeSession(unittest.TestCase):
    def test_launch_failure_stages_do_not_export_exception_or_launch_container(self):
        with patch.object(native_session, 'workspace', return_value=('firewall', 'image')), \
                patch.object(native_session.native_apps, 'unpack') as unpack, \
                patch.object(native_session.native_apps, 'unpack_keyring'), \
                patch.object(native_session, 'private_home'), patch.object(native_session, 'keyring_password') as prompt, \
                patch.object(subprocess, 'Popen') as docker:
            for stage in ('package', 'keyring_input', 'cancelled'):
                unpack.side_effect = ValueError('private') if stage == 'package' else None
                prompt.side_effect = native_session.LaunchFailure('cancelled') if stage == 'cancelled' else OSError('private')
                with self.assertRaises(native_session.LaunchFailure) as error:
                    native_session.run_session('claude', Path('/tmp/synthetic'), True)
                self.assertEqual(str(error.exception), stage)
            docker.assert_not_called()

    def test_status_distinguishes_consent_from_unverified_session(self):
        with patch.object(native_session, 'check_session', side_effect=[
                {'passed': False, 'first_run': True, 'checks': {'desktop_ready': True}},
                {'passed': False, 'checks': {'identity': False}}, ValueError('private'), {'passed': True}]):
            self.assertEqual(native_session.session_status('chrome')['state'], 'awaiting_consent')
            self.assertEqual(native_session.session_status('chrome')['state'], 'unverified')
            self.assertEqual(native_session.session_status('chrome'), {'state': 'unverified', 'passed': False})
            self.assertEqual(native_session.session_status('claude')['state'], 'ready')

    def test_session_guard_rejects_changed_identity_and_isolation(self):
        labels = {'agent-harbor.workspace': str(ROOT), 'agent-harbor.app': 'chrome',
                  'agent-harbor.package': native_session.native_apps.package('chrome')[0]['sha256']}
        security = ['no-new-privileges:true', 'seccomp=' + native_session.PROFILE.read_text()]
        container = {
            'Image': 'locked', 'AppArmorProfile': 'docker-default', 'State': {'Running': True, 'Paused': False},
            'Config': {'Labels': labels, 'Entrypoint': ['/opt/google/chrome/chrome'],
                       'User': f'{os.getuid()}:{os.getgid()}', 'Cmd': ['--proxy-server=' + native_session.PROXY]},
            'HostConfig': {'NetworkMode': 'container:firewall', 'SecurityOpt': security, 'CapDrop': ['ALL'],
                           'ReadonlyRootfs': True, 'Privileged': False, 'Tmpfs': {'/config': 'mode=0700'}},
            'Mounts': [{'Destination': '/opt/google/chrome', 'RW': False},
                       {'Destination': '/etc/opt/chrome/policies/managed/sandbox-proxy.json', 'RW': False,
                        'Source': str(ROOT / 'policies/chrome-managed.json')}],
        }
        for target, source in native_session.link_files('chrome').items():
            container['Mounts'].append({'Destination': target, 'RW': False, 'Source': str(source)})
        self.assertTrue(all(native_session.session_checks('chrome', container, 'firewall', 'locked').values()))
        container['Mounts'].append({'Destination': '/config/Downloads', 'Type': 'bind', 'RW': True,
                                    'Source': str(ROOT / 'native-data/downloads')})
        self.assertFalse(native_session.session_checks('chrome', container, 'firewall', 'locked')['workspace_files'])
        container['Mounts'].pop()
        labels['agent-harbor.package'] = 'changed'
        security.pop()
        container['HostConfig']['Tmpfs'] = {}
        container['Mounts'][1]['RW'] = True
        container['Mounts'][2]['Source'] = '/tmp/other'
        checks = native_session.session_checks('chrome', container, 'other', 'locked')
        for key in ('identity', 'firewall', 'seccomp_profile', 'profile_isolated', 'managed_proxy', 'link_handler'):
            self.assertFalse(checks[key])

    def test_reject_foreign_container_before_exec(self):
        result = subprocess.CompletedProcess([], 0, '[{}]')
        with patch.object(native_session, 'workspace', return_value=('id', 'image')), \
                patch.object(native_session.harbor, 'docker', return_value=result) as docker, \
                patch.object(native_session, 'session_checks', return_value={'identity': False}):
            self.assertFalse(native_session.check_session('chrome')['passed'])
            docker.assert_called_once_with('inspect', 'harbor-native-chrome')

    def test_private_profiles_are_per_app_and_reused(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(native_session, 'ROOT', Path(temp)):
            home = native_session.private_home('chrome')
            self.assertEqual(home.stat().st_mode & 0o777, 0o700)
            (home / 'fixture').write_text('synthetic')
            offline.project_mounts(Path(temp), create=True)
            args = native_session.command('chrome', Path('/tmp/staged'), 'a' * 64, 'image', persistent=True)
            self.assertIn(f'type=bind,src={home},dst=/config,bind-recursive=disabled', args)
            self.assertIn(f'type=bind,src={home.parent}/downloads,dst=/config/Downloads,bind-recursive=disabled', args)
            self.assertNotIn(str(home.parent / 'projects'), ' '.join(args))
            self.assertFalse(any(option.startswith('/config:') for option in args))
            self.assertEqual((native_session.private_home('chrome') / 'fixture').read_text(), 'synthetic')
            self.assertFalse((native_session.private_home('claude') / 'fixture').exists())

    def test_application_mount_targets_are_private_and_empty(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(native_session, 'ROOT', Path(temp)):
            for app, name in [('chrome', 'Downloads'), ('claude', 'projects')]:
                target = native_session.mount_home(app) / name
                self.assertEqual(target.stat().st_uid, os.getuid())
                self.assertEqual(target.stat().st_mode & 0o777, 0o700)
                self.assertEqual(native_session.mount_home(app), target.parent)
                (target / 'existing').write_text('keep')
                with self.assertRaises(ValueError):
                    native_session.mount_home(app)
                target.rename(target.parent / 'original')
                target.symlink_to(Path(temp))
                with self.assertRaises(ValueError):
                    native_session.mount_home(app)
                self.assertEqual((target.parent / 'original/existing').read_text(), 'keep')

    def test_desktop_project_mounts_do_not_hide_existing_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / '.harbor').mkdir()
            previous = root / 'webtop-data/projects/Downloads'
            previous.mkdir(parents=True)
            (previous / 'existing').write_text('keep')
            with self.assertRaises(ValueError):
                offline.desktop_mounts(root)
            self.assertFalse((root / 'native-data').exists())
            (previous / 'existing').unlink()
            volumes = offline.desktop_mounts(root)
            self.assertEqual({item['target'] for item in volumes if not item['read_only']},
                             {'/config/projects', '/config/projects/Downloads'})
            self.assertTrue(all(not item['bind']['create_host_path'] for item in volumes))
            placeholder = root / 'native-data/projects/Downloads'
            (placeholder / 'hidden').write_text('keep')
            with self.assertRaises(ValueError):
                offline.project_mounts(root)
            self.assertEqual((placeholder / 'hidden').read_text(), 'keep')

    def test_project_permissions_and_redirects(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            mounts = offline.project_mounts(root, create=True)
            for directory in mounts.values():
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            downloads = mounts['/config/projects/Downloads']
            downloads.chmod(0o755)
            with self.assertRaises(ValueError):
                offline.project_mounts(root)
            downloads.rmdir()
            downloads.symlink_to(root)
            with self.assertRaises(ValueError):
                offline.project_mounts(root, create=True)

    def test_mutable_mounts_are_limited_to_expected_directories(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(native_session, 'ROOT', Path(temp).resolve()):
            expected = offline.project_mounts(Path(temp).resolve(), create=True)
            self.assertEqual(native_session.file_mounts('claude'), expected)
            self.assertEqual(native_session.file_mounts('chrome'), {'/config/Downloads': expected['/config/projects/Downloads']})
            container = {'Mounts': [{'Type': 'bind', 'Source': str(source), 'Destination': dest, 'RW': True}
                                    for dest, source in expected.items()]}
            container['Config'] = {'Env': ['FILE_MANAGER_PATH=/config/other']}
            self.assertFalse(native_session.verify.native_files(Path(temp).resolve(), container))
            container['Config']['Env'] = ['FILE_MANAGER_PATH=/config/projects']
            self.assertTrue(native_session.verify.native_files(Path(temp).resolve(), container))
            with self.assertRaisesRegex(ValueError, 'requires /config/projects'):
                offline.install(Path(temp), None, {'FILE_MANAGER_PATH': '/config/other'}, None, None, None, 'arm64')
            for bad in ({'RW': False}, {'Type': 'volume'}, {'Source': '/different'}):
                changed = {'Mounts': [dict(container['Mounts'][0], **bad), container['Mounts'][1]]}
                self.assertFalse(native_session.verify.project_access(changed, expected))

    def test_refuse_profile_redirect_and_shared_directory(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(native_session, 'ROOT', Path(temp)):
            base = Path(temp) / 'native-data'
            base.mkdir(mode=0o700)
            (base / 'chrome').symlink_to(Path(temp))
            with self.assertRaises(ValueError):
                native_session.private_home('chrome')
            base.chmod(0o755)
            with self.assertRaises(ValueError):
                native_session.private_home('claude')
            self.assertFalse((base / 'claude').exists())

    def test_app_only_profile(self):
        profile = json.loads(native_session.PROFILE.read_text())
        self.assertEqual(profile['defaultAction'], 'SCMP_ACT_ERRNO')
        rules = profile['syscalls']
        allowed = {name for rule in rules if rule['action'] == 'SCMP_ACT_ALLOW' for name in rule['names']}
        self.assertFalse(allowed.intersection({'mount', 'setns', 'clone3', 'ptrace', 'process_vm_readv', 'process_vm_writev'}))
        for rule in rules:
            if 'unshare' in rule['names']:
                self.assertEqual(rule['args'], [{'index': 0, 'op': 'SCMP_CMP_EQ', 'value': 0x10000000}])
        self.assertEqual(hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest(),
                         'a58668f84caf42986fe22418ec221e7576e9f06fe82b50c3901eb7c42df76a88')
        self.assertNotIn(native_session.PROFILE.name, (ROOT / 'compose.yaml').read_text())

    def test_disposable_nonprivileged_session(self):
        for app in ('chrome', 'claude'):
            image = offline.ARM_IMAGES['webtop'][1]
            args = native_session.command(app, Path('/tmp/staged'), 'a' * 64, image)
            for required in ('--read-only', '--pull=never', '--cap-drop=ALL', '--security-opt=no-new-privileges:true',
                             '--network=container:' + 'a' * 64, '--proxy-server=http://127.0.0.1:2080', image):
                self.assertIn(required, args)
            mounts = [args[index + 1] for index, value in enumerate(args) if value == '--mount']
            self.assertEqual(len(mounts), 5 if app == 'chrome' else 4)
            self.assertIn(f'type=bind,src={native_session.OPENER},dst=/usr/bin/xdg-open,readonly', mounts)
            self.assertTrue(all(item.endswith(',readonly') for item in mounts))
            self.assertNotIn('--no-sandbox', args)
            self.assertNotIn('docker.sock', ' '.join(args))

    def test_changed_workspace_prevents_launch(self):
        with patch.object(native_session, 'workspace', side_effect=[('first', 'image'), ('second', 'image')]), \
                patch.object(native_session.native_apps, 'unpack'), patch.object(subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'changed'):
                native_session.launch('chrome', Path('/tmp/input'))
            run.assert_not_called()

    def test_failed_preflight_does_not_unpack(self):
        with patch.object(native_session, 'workspace', side_effect=ValueError('blocked')), \
                patch.object(native_session.native_apps, 'unpack') as unpack:
            with self.assertRaisesRegex(ValueError, 'blocked'):
                native_session.launch('claude', Path('/tmp/input'))
            unpack.assert_not_called()
