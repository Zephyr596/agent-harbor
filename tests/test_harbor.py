import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / 'tools'))
import harbor
import probe_host
import rollback
import verify

SECRET = 'AAAAAAAAAAAAAAAAAAAAAA=='
CONFIG = {'EGRESS_SERVER_IP': '192.0.2.10', 'SS_PASSWORD': SECRET}


class Harbor(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        for line in (SOURCE / 'checksums.sha256').read_text().splitlines() + ['  checksums.sha256']:
            name = line.split('  ', 1)[1]
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SOURCE / name, target)
        self.states = {}
        self.actions = []
        self.failure = None
        for key, value in [('ROOT', self.root), ('docker', self.docker), ('host_checks', lambda: {'ubuntu_24_04_x86_64': True})]:
            change = patch.object(harbor, key, value)
            change.start()
            self.addCleanup(change.stop)

    def docker(self, *args, timeout=30):
        if args[0] == 'ps':
            lines = [f'sandbox-{name}\t{state}\tbrowser-sandbox\t{self.root}\t{name}' for name, state in self.states.items()]
            return subprocess.CompletedProcess(args, 0, '\n'.join(lines))
        self.assertEqual(args[:5], ('compose', '--env-file', '.env', '-f', 'compose.yaml'))
        action = args[5]
        self.actions.append(action)
        if action == self.failure:
            return subprocess.CompletedProcess(args, 1, SECRET, SECRET)
        if action in ('up', 'start', 'stop'):
            self.states = dict.fromkeys(harbor.SERVICES, 'exited' if action == 'stop' else 'running')
        if action == 'rm':
            self.assertEqual(args[6:], ('-f', 'firewall', 'singbox', 'webtop'))
            self.states.clear()
        return subprocess.CompletedProcess(args, 0)

    def invoke(self, command, supplied=None, error=None, paths=()):
        args = ['harbor', command, *map(str, paths), '--json'] + (['--stdin'] if supplied is not None else [])
        output, progress = io.StringIO(), io.StringIO()
        previous = os.umask(0o077)
        try:
            with patch.multiple(sys, argv=args, stdin=io.StringIO(json.dumps(supplied)), stdout=output, stderr=progress):
                result = harbor.main()
        finally:
            os.umask(previous)
        self.assertNotIn(SECRET, output.getvalue() + progress.getvalue())
        for line in progress.getvalue().splitlines():
            event = json.loads(line)
            self.assertEqual(set(event), {'command', 'step'})
            self.assertEqual(event['command'], command)
        report = json.loads(output.getvalue())
        self.assertEqual(report.get('error'), error, report)
        self.assertEqual(result, int(error is not None))
        return report

    def test_platform_discovery_does_not_grant_support(self):
        for system, machine, release, supported in [('Darwin', 'arm64', '24', False),
                                                    ('Windows', 'AMD64', '10', False),
                                                    ('Linux', 'x86_64', 'microsoft-standard-WSL2', False),
                                                    ('Linux', 'x86_64', 'generic', True)]:
            with self.subTest(system=system, release=release), patch.dict(os.environ, {}, clear=True), \
                    patch.object(probe_host.platform, 'system', return_value=system), \
                    patch.object(probe_host.platform, 'machine', return_value=machine), \
                    patch.object(probe_host.platform, 'release', return_value=release), \
                    patch.object(probe_host.platform, 'freedesktop_os_release', return_value={'ID': 'ubuntu', 'VERSION_ID': '24.04'}), \
                    patch.object(shutil, 'which', return_value='/synthetic/bin'), \
                    patch.object(subprocess, 'run', side_effect=AssertionError('must not start a runtime')):
                result = probe_host.probe()
                self.assertEqual(result['platform_matches_installer'], supported)
                self.assertFalse(result['engine_checked'])
                self.assertEqual('experimental_mac' in result, system == 'Darwin')
                if not supported:
                    self.assertEqual(result['next'], 'stop')

    def test_wsl_never_runs_regular_install_or_opens_runtime(self):
        with patch.object(probe_host, 'is_wsl', return_value=True):
            for command in ('init', 'install', 'doctor', 'open', 'start', 'control'):
                self.invoke(command, error='wsl_unverified')
            self.invoke('doctor', paths=['--static'])
            self.assertFalse((self.root / '.env').exists())
            self.assertFalse((self.root / '.harbor').exists())
            self.assertEqual(self.actions, [])

    def test_mac_experiment_only_suggests_read_only_diagnosis(self):
        with patch.object(os, 'getuid', return_value=501), patch.object(shutil, 'disk_usage') as usage, \
                patch.object(shutil, 'which', return_value='/synthetic/bin') as which:
            usage.return_value.free = 16 * 1024**3
            result = probe_host.mac_experiment()
            self.assertTrue(result['requires_opt_in'])
            self.assertFalse(result['versions_checked'])
            self.assertEqual(result['next'], 'mac/Harbor.command diagnose')
            which.return_value = None
            usage.return_value.free -= 1
            result = probe_host.mac_experiment()
            self.assertEqual(result['next'], 'stop')
            self.assertIn('colima_missing', result['blockers'])
            self.assertIn('creation_disk_below_16_gib', result['blockers'])

    def test_ssh_only_host(self):
        checks = {'ubuntu_24_04_x86_64': True, 'tailscale_cli': False}
        with patch.object(harbor, 'host_checks', return_value=checks):
            self.invoke('doctor')
            self.invoke('install', CONFIG)
            self.invoke('open', error='preflight')
            self.invoke('doctor', paths=['--runtime'], error='preflight')
            self.invoke('acceptance', paths=['before-reboot', 'ssh-only', '--runtime'], error='preflight')

    def test_native_egress_does_not_require_serve_or_accept_local_results(self):
        self.invoke('install', CONFIG)
        paths = ['--experimental-arm64', '--egress']
        summary = {'passed': True, 'mode': 'egress', 'results': {'direct_public_blocked': True,
                                                               'direct_drop_observed': True,
                                                               'proxy_returns_public_ipv4': True}}
        with patch.object(harbor, 'host_checks', return_value={'native_engine': True, 'tailscale_cli': False}), \
                patch.object(harbor, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(summary))
            self.assertTrue(self.invoke('doctor', paths=paths)['checks']['egress'])
            self.assertEqual(run.call_args.args[-2:], ('--json', '--egress'))
            for change in [{'mode': 'local'}, {'results': {}}, {'results': {'direct_public_blocked': True}}]:
                run.return_value = subprocess.CompletedProcess([], 0, json.dumps(summary | change))
                self.invoke('doctor', paths=paths, error='egress')
            self.invoke('doctor', paths=['--experimental-arm64', '--runtime'], error='native_local')

    def test_offline_missing_never_pulls(self):
        report = self.invoke('install', CONFIG, 'offline_install', ['--offline', self.root / 'missing'])
        self.assertEqual(report['offline_stage'], 'verify_offline')
        self.assertEqual(self.actions, ['config'])

    def test_native_offline_required_before_configuration(self):
        self.invoke('install', CONFIG, 'native_offline', ['--experimental-arm64'])
        self.assertFalse((self.root / '.env').exists())
        self.assertFalse(self.actions)

    def test_native_session_blocks_stop(self):
        self.invoke('install', CONFIG)
        with patch.object(harbor, 'host_checks', return_value={'ubuntu_24_04_arm64': True}), \
                patch.object(harbor, 'inventory', return_value=self.states), \
                patch.object(harbor, 'docker', return_value=subprocess.CompletedProcess([], 0, 'harbor-native-chrome\n')):
            report = self.invoke('stop', error='native_busy', paths=['--experimental-arm64'])
        self.assertEqual(report['native_sessions'], ['harbor-native-chrome'])
        self.assertNotIn('stop', self.actions)

    def test_native_status_probes_only_present_apps(self):
        self.invoke('install', CONFIG)
        result = subprocess.CompletedProcess([], 0, 'harbor-native-chrome\nother\n')
        with patch.object(harbor, 'host_checks', return_value={'ubuntu_24_04_arm64': True}), \
                patch.object(harbor, 'inventory', return_value=self.states), \
                patch.object(harbor, 'docker', return_value=result), \
                patch('native_session.session_status', return_value={'state': 'awaiting_consent', 'passed': False}) as probe:
            report = self.invoke('status', paths=['--experimental-arm64'])
        probe.assert_called_once_with('chrome')
        self.assertEqual(report['native_apps']['chrome']['state'], 'awaiting_consent')
        self.assertEqual(report['native_apps']['claude'], {'state': 'absent', 'passed': False})

    def test_profile_snapshot_and_recovery(self):
        self.invoke('install', CONFIG)
        self.invoke('stop')
        base = self.root / 'native-data'
        base.mkdir(mode=0o700)
        profile = base / 'chrome'
        profile.mkdir(mode=0o700)
        (profile / 'sample').write_text('fixture')
        for name in ('projects', 'downloads'):
            (base / name).mkdir(mode=0o700)
            (base / name / '样本 01.bin').write_bytes(bytes(range(256)))
        with tempfile.TemporaryDirectory() as temp:
            saved = Path(temp).resolve() / 'private'
            restored = saved.parent / 'new'
            self.invoke('backup', paths=[saved])
            self.invoke('restore', paths=[saved, restored])
            self.assertEqual((restored / 'native-data/chrome/sample').read_text(), 'fixture')
            for name in ('projects', 'downloads'):
                self.assertEqual((restored / 'native-data' / name / '样本 01.bin').read_bytes(), bytes(range(256)))
            (saved / 'native-data/chrome/sample').write_text('changed')
            self.invoke('restore', paths=[saved, saved.parent / 'rejected'], error='snapshot')

    def test_egress_mode_selection(self):
        self.invoke('init', {})
        values = harbor.read_env(self.root / '.env')
        self.assertEqual((values['EGRESS_MODE'], values['EGRESS_SERVER_IP'], values['SS_PASSWORD']), ('direct', '', ''))
        (self.root / '.env').unlink()
        self.invoke('init', CONFIG)
        self.assertEqual(harbor.read_env(self.root / '.env')['EGRESS_MODE'], 'shadowsocks')
        (self.root / '.env').unlink()
        self.invoke('init', {'EGRESS_MODE': 'direct', **CONFIG}, 'configuration')
        self.invoke('init', {'EGRESS_MODE': 'shadowsocks'}, 'configuration')
        self.invoke('init', {'EGRESS_MODE': 'socks5'}, 'configuration')
        self.assertFalse((self.root / '.env').exists())

    def test_env_without_mode_still_validates(self):
        values = harbor.read_env(self.root / '.env.example') | {'EGRESS_SERVER_IP': '192.0.2.10', 'SS_PASSWORD': SECRET}
        del values['EGRESS_MODE']
        self.assertEqual(json.loads(harbor.validate(values))['outbounds'][0]['type'], 'shadowsocks')
        with self.assertRaises(harbor.Failure):
            harbor.validate(values | {'UNKNOWN': 'x'})

    def test_private_configuration(self):
        self.invoke('init', {**CONFIG, 'SS_PASSWORD': SECRET + '\nCOMPOSE_FILE=x'}, 'format')
        self.invoke('init', {**CONFIG, 'EGRESS_SERVER_PORT': '53'}, 'port')
        self.invoke('init', {**CONFIG, 'WEBTOP_IMAGE': 'latest'}, 'fields')
        self.assertFalse((self.root / '.env').exists())
        self.invoke('init', CONFIG)
        self.assertEqual((self.root / '.env').stat().st_mode & 0o777, 0o600)
        self.invoke('init', CONFIG, 'exists')
        self.assertFalse((self.root / 'webtop-data').exists())

    def test_reboot_comparison(self):
        self.invoke('install', CONFIG)
        previous = list(self.actions)
        fixture = self.root / 'webtop-data/projects/harbor-check.csv'
        original = self.root / 'validation/harbor-check.csv'
        before = ['before-reboot', 'alpha-01']
        after = ['after-reboot', 'alpha-01']
        record = self.root / '.harbor/acceptance/alpha-01.json'
        app = {'installed': True, 'running': True, 'recovery': False, 'version': '5.0'}

        def apps(report):
            report.update(claude=app, chrome=app, desktop_ready=True, keyring=True, busy=False)

        with patch.object(harbor.acceptance, 'identities', return_value=('machine-1', 'boot-1')) as identity, \
                patch.object(harbor, 'read_apps', apps), patch.object(harbor, 'diagnostic') as diagnostic:
            self.invoke('acceptance', paths=after, error='acceptance')
            self.invoke('acceptance', paths=before, error='acceptance')
            self.assertFalse(record.exists())
            fixture.symlink_to(original)
            self.invoke('acceptance', paths=before, error='acceptance')
            fixture.unlink()
            shutil.copy2(original, fixture)
            report = self.invoke('acceptance', paths=before)
            self.assertEqual(record.stat().st_mode & 0o777, 0o600)
            self.assertNotIn('machine-1', record.read_text() + json.dumps(report))
            self.assertNotIn('boot-1', record.read_text() + json.dumps(report))
            self.assertEqual(diagnostic.call_args.args[0], 'local')
            diagnostic.reset_mock()
            self.invoke('acceptance', paths=before, error='acceptance')
            self.invoke('acceptance', paths=after + ['--runtime'], error='acceptance')
            unchanged = self.invoke('acceptance', paths=after, error='acceptance')
            self.assertFalse(unchanged['checks']['boot_changed'])
            identity.return_value = ('machine-2', 'boot-2')
            other = self.invoke('acceptance', paths=after, error='acceptance')
            self.assertFalse(other['checks']['same_host'])
            diagnostic.assert_not_called()
            identity.return_value = ('machine-1', 'boot-2')
            app['version'] = '6.0'
            mismatch = self.invoke('acceptance', paths=after, error='acceptance')
            self.assertFalse(mismatch['checks']['versions_match'])
            app.update(version='5.0', running=False)
            self.invoke('acceptance', paths=after, error='acceptance')
            app['running'] = True
            fixture.write_bytes(b'changed')
            self.invoke('acceptance', paths=after, error='acceptance')
            shutil.copy2(original, fixture)
            passed = self.invoke('acceptance', paths=after)
            self.assertTrue(passed['checks']['boot_changed'])
            self.assertTrue(passed['checks']['fixture_matches'])
            self.assertEqual(self.actions, previous)
            record.write_text(json.dumps({**json.loads(record.read_text()), 'boot': ''}))
            self.invoke('acceptance', paths=after, error='acceptance')

    def test_reboot_does_not_start_stopped_services(self):
        self.invoke('install', CONFIG)
        self.invoke('stop')
        self.invoke('acceptance', paths=['after-reboot', 'test'], error='offline')
        self.assertEqual(self.actions[-1], 'stop')

    def test_retry_lifecycle_and_loss(self):
        self.failure = 'pull'
        self.invoke('install', CONFIG, 'pull')
        data = self.root / 'webtop-data'
        sentinel = data / 'projects/work'
        sentinel.write_text('kept')
        self.failure = None
        self.invoke('install')
        self.assertEqual(self.actions, ['config', 'pull', 'config', 'pull', 'build', 'up'])
        self.invoke('install')
        self.assertEqual(self.actions.count('up'), 1)
        self.invoke('stop')
        self.assertEqual(self.invoke('status')['services']['webtop'], 'exited')
        self.invoke('start')
        self.assertEqual(sentinel.read_text(), 'kept')
        self.states.clear()
        data.rename(self.root / 'saved')
        self.invoke('install', error='drift')
        self.assertFalse(data.exists())

    def test_interrupted_initialization_does_not_reseed(self):
        link = os.link

        def interrupt(source, target):
            if target == self.root / '.harbor/install':
                raise KeyboardInterrupt
            link(source, target)

        with patch.object(os, 'link', interrupt):
            self.invoke('install', CONFIG, 'input_or_io')
        project = self.root / 'webtop-data/projects/sample'
        project.write_text('preserved')
        with patch.object(harbor, 'prepare', side_effect=AssertionError('unexpected reseed')):
            self.invoke('install')
        self.assertEqual(project.read_text(), 'preserved')
        self.assertFalse((self.root / '.harbor/pending').exists())

    def test_no_takeover(self):
        (self.root / 'webtop-data').mkdir()
        self.invoke('install', CONFIG, 'existing')
        wrong = 'sandbox-webtop\trunning\tbrowser-sandbox\t/other\twebtop'
        with patch.object(harbor, 'docker', return_value=subprocess.CompletedProcess([], 0, wrong)):
            self.invoke('stop', error='conflict')
        self.assertEqual(self.actions, [])

    def test_uninstall_requires_stopped_and_keeps_private_data(self):
        self.invoke('install', CONFIG)
        document = self.root / 'webtop-data/projects/document'
        document.write_text('persistent')
        self.invoke('uninstall', error='confirmation')
        self.invoke('uninstall', paths=['--confirm'], error='online')
        self.invoke('stop')
        self.invoke('uninstall', paths=['--confirm'])
        self.invoke('uninstall', paths=['--confirm'])
        self.assertEqual(self.actions.count('rm'), 1)
        self.assertTrue((self.root / '.harbor/install').is_file())
        self.assertNotIn('prepared', self.invoke('install')['steps'])
        self.assertEqual(document.read_text(), 'persistent')

    def test_open_only_discloses_private_route_after_local_validation(self):
        self.invoke('install', CONFIG)
        route = {'Handlers': {'/': {'Proxy': 'https+insecure://127.0.0.1:3001'}}}
        serve = {'TCP': {'443': {'HTTPS': True}}, 'Web': {'node.example.ts.net:443': route}}
        local = {'passed': True, 'mode': 'local', 'results': {'desktop_https': True}}
        real_run = harbor.run

        def commands(*args, **options):
            if '--static' in args:
                return real_run(*args, **options)
            if args[0] == 'tailscale':
                self.assertTrue(local['passed'])
                self.assertEqual(args, ('tailscale', 'serve', 'status', '--json'))
                return subprocess.CompletedProcess(args, 0, json.dumps(serve))
            self.assertIn('--local', args)
            return subprocess.CompletedProcess(args, 0, json.dumps(local))

        with patch.object(harbor, 'run', commands):
            self.assertEqual(self.invoke('open')['url'], 'https://node.example.ts.net/')
            serve['AllowFunnel'] = {'node.example.ts.net:443': True}
            self.assertNotIn('url', self.invoke('open', error='serve'))
            serve.pop('AllowFunnel')
            serve['Web']['other.example.ts.net:443'] = route
            self.assertNotIn('url', self.invoke('open', error='serve'))
            serve['Web'] = {'node.invalid/redirect.ts.net:443': route}
            self.assertNotIn('url', self.invoke('open', error='serve'))
            local['passed'] = False
            self.assertNotIn('url', self.invoke('open', error='local'))

    def test_drift_and_integrity(self):
        self.invoke('install', CONFIG)
        (self.root / 'config/sing-box.json').write_text('{}')
        self.invoke('start', error='drift')
        (self.root / 'compose.yaml').write_text('changed')
        self.invoke('install', error='integrity')

    def test_static_entry_point(self):
        result = subprocess.run([str(self.root / 'harbor'), 'doctor', '--static', '--json'], cwd='/', capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['checks'], {'integrity': True})
        self.assertFalse((self.root / '.harbor').exists())

    def test_discovery_without_services_or_secrets(self):
        with patch.object(harbor, 'docker', side_effect=AssertionError('offline only')):
            capabilities = self.invoke('capabilities')
        self.assertEqual(set(capabilities['commands']), set(harbor.COMMANDS))
        self.assertIn('rollback-claude', capabilities['app_actions'])
        self.assertEqual(capabilities['install']['required'],
                         {'direct': [], 'shadowsocks': ['EGRESS_MODE', 'EGRESS_SERVER_IP', 'SS_PASSWORD']})
        self.assertEqual(capabilities['install']['default_egress_mode'], 'direct')
        self.assertFalse((self.root / '.harbor').exists())
        result = subprocess.run([str(self.root / 'harbor'), 'uninstall', '--conf'], capture_output=True)
        self.assertEqual(result.returncode, 2)

    def test_snapshot_and_offline_recovery(self):
        self.invoke('install', CONFIG)
        data = self.root / 'webtop-data'
        project = data / 'projects'
        document = project / 'sample'
        document.write_bytes(b'private data')
        document.chmod(0o600)
        os.link(document, project / 'second')
        (project / 'link').symlink_to('/config/projects/sample')
        (project / 'broken').symlink_to('missing')
        with tempfile.TemporaryDirectory() as temp:
            saved = Path(temp).resolve() / 'private'
            restored = saved.parent / 'new'
            self.invoke('backup', paths=[saved], error='online')
            self.assertFalse(saved.exists())
            self.invoke('stop')
            self.invoke('backup', paths=[self.root / 'unsafe'], error='snapshot')
            self.invoke('backup', paths=[saved])
            self.assertEqual(saved.stat().st_mode & 0o777, 0o700)
            self.assertEqual(set(item.name for item in saved.iterdir()), {'.env', 'snapshot.json', 'webtop-data'})
            self.invoke('backup', paths=[saved], error='snapshot')
            document.write_bytes(b'after backup')
            with patch.object(harbor, 'docker', side_effect=AssertionError('offline only')):
                self.invoke('restore', paths=[saved, restored])
            self.assertEqual(document.read_bytes(), b'after backup')
            copied = restored / 'webtop-data/projects'
            self.assertEqual((copied / 'sample').read_bytes(), b'private data')
            self.assertEqual((copied / 'sample').stat().st_mode & 0o777, 0o600)
            self.assertTrue((copied / 'sample').samefile(copied / 'second'))
            self.assertEqual(os.readlink(copied / 'link'), '/config/projects/sample')
            self.assertTrue((copied / 'broken').is_symlink())
            self.assertEqual((restored / 'config/sing-box.json').stat().st_mode & 0o777, 0o600)
            self.invoke('restore', paths=[saved, restored], error='snapshot')
            self.states.clear()
            with patch.object(harbor, 'ROOT', restored), patch.object(self, 'root', restored):
                self.assertNotIn('prepared', self.invoke('install')['steps'])
            (saved / 'webtop-data/projects/sample').write_bytes(b'changed')
            rejected = saved.parent / 'rejected'
            self.invoke('restore', paths=[saved, rejected], error='snapshot')
            self.assertFalse(rejected.exists())

    @unittest.skipUnless(os.geteuid(), 'Private recovery requires a normal user')
    def test_archive_restore_without_unpack_or_overwrite(self):
        self.invoke('install', CONFIG)
        self.invoke('stop')
        native = self.root / 'native-data'
        native.mkdir(mode=0o700)
        sample = native / '样本'
        sample.write_bytes(b'private sample')
        project = self.root / 'webtop-data/projects'
        os.link(sample, project / 'copy')
        (project / 'link').symlink_to('/config/projects/copy')
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            saved = folder / 'snapshot'
            target = folder / 'restored'
            self.invoke('backup', paths=[saved])
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode='w') as archive:
                archive.add(saved, arcname='snapshot')
            payload = stream.getvalue()
            path = folder / f'harbor-private-{hashlib.sha256(payload).hexdigest()}.tar'
            path.write_bytes(payload)
            path.chmod(0o600)
            args = ['--archive', path, target]
            with patch.object(harbor, 'docker', side_effect=AssertionError('offline only')):
                self.invoke('restore', paths=args)
            self.assertTrue((target / 'native-data/样本').samefile(target / 'webtop-data/projects/copy'))
            self.assertEqual(os.readlink(target / 'webtop-data/projects/link'), '/config/projects/copy')
            self.assertEqual(harbor.snapshot.inspect_tree(target), harbor.snapshot.inspect_tree(saved))
            self.assertEqual((target / '.harbor/install').read_text(), harbor.snapshot.fingerprint(target))
            self.assertEqual((target / 'config/sing-box.json').stat().st_mode & 0o777, 0o600)
            self.invoke('restore', paths=args, error='snapshot')
            shutil.rmtree(target)
            publish = harbor.snapshot.publish_new

            def concurrent_create(stage, destination):
                destination.mkdir()
                publish(stage, destination)

            with patch.object(harbor.snapshot, 'publish_new', side_effect=concurrent_create):
                self.invoke('restore', paths=args, error='snapshot')
            target.rmdir()
            with patch.object(harbor.private_check, 'write_tree', side_effect=OSError('disk full')):
                self.invoke('restore', paths=args, error='snapshot')
            path.write_bytes(payload[:-1])
            self.invoke('restore', paths=args, error='snapshot')
            self.assertEqual(set(folder.iterdir()), {saved, path})

    def test_failed_snapshot_leaves_no_partial_copy(self):
        self.invoke('install', CONFIG)
        self.invoke('stop')
        os.mkfifo(self.root / 'webtop-data/projects/fifo')
        with tempfile.TemporaryDirectory() as temp:
            self.invoke('backup', paths=[Path(temp) / 'private'], error='snapshot')
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_chrome_login_prerequisite(self):
        self.invoke('install', CONFIG)
        self.invoke('app', paths=['install-chrome', '--offline', self.root], error='chrome_bundle')
        spec = json.loads((self.root / 'apps.lock.json').read_bytes())['chrome']
        layer = self.root / 'webtop-data/proot-apps/ghcr.io_linuxserver_proot-apps_chrome'
        policy = layer / 'etc/opt/chrome/policies/managed/sandbox-proxy.json'
        policy.parent.mkdir(parents=True)
        shutil.copyfile(self.root / 'policies/chrome-managed.json', policy)
        (layer / 'SHALAYER').write_text(spec['layer_digest'])
        chrome = {'installed': True, 'version': spec['observed_package_version'], 'running': False}

        def apps(report):
            report.update(chrome=chrome, desktop_ready=True, busy=False)

        with patch.object(harbor, 'read_apps', apps), patch.object(harbor, 'diagnostic') as diagnostic:
            self.invoke('app', paths=['browser-check'], error='browser_not_ready')
            chrome['first_run'] = True
            self.invoke('app', paths=['browser-check'], error='chrome_first_run')
            chrome['first_run'] = False
            chrome['running'] = True
            self.assertTrue(self.invoke('app', paths=['browser-check'])['checks']['chrome_window'])
            policy.write_text('{}')
            self.invoke('app', paths=['browser-check'], error='browser_not_ready')
            self.assertEqual(diagnostic.call_count, 4)

    def test_read_only_resources(self):
        self.invoke('install', CONFIG)
        rows = '\n'.join(f'sandbox-{name}\t1.50%\t1.25MiB / 2GiB' for name in harbor.SERVICES)

        def stats(*args):
            if args[0] == 'ps':
                return self.docker(*args)
            self.assertEqual(args[:2], ('stats', '--no-stream'))
            return subprocess.CompletedProcess(args, 0, rows)

        with patch.object(harbor, 'docker', stats), patch.object(harbor.resources, 'host_used', return_value=100):
            report = self.invoke('resources', paths=['--samples', '1'])
            total = report['resources']['summary']['workspace']
            self.assertEqual(total['memory_bytes']['median'], 3932160)
            self.assertEqual(total['cpu_percent']['peak'], 4.5)
            rows = rows.splitlines()[0]
            self.invoke('resources', paths=['--samples', '1'], error='resources')

    def test_native_resources_include_only_stable_owned_applications(self):
        self.invoke('install', CONFIG)
        paths = ['--experimental-arm64', '--samples', '1']
        identifier = 'a' * 64
        live = f'harbor-native-chrome\t{identifier}\trunning\t{self.root}\tchrome\n'
        rows = '\n'.join(f'sandbox-{name}\t1%\t1MiB / 4GiB' for name in harbor.SERVICES)
        rows += '\nharbor-native-chrome\t10%\t20MiB / 4GiB'
        snapshots = [live, live]

        def stats(*args):
            if args[0] == 'stats':
                self.assertEqual(args[-1], identifier)
                return subprocess.CompletedProcess(args, 0, rows)
            if '--no-trunc' in args:
                return subprocess.CompletedProcess(args, 0, snapshots.pop(0))
            return subprocess.CompletedProcess(args, 0, 'harbor-native-chrome\n')

        with patch.object(harbor, 'host_checks', return_value={'native_engine': True}), \
                patch.object(harbor, 'inventory', return_value=self.states), patch.object(harbor, 'docker', stats), \
                patch.object(harbor.resources, 'host_used', return_value=100):
            report = self.invoke('resources', paths=paths)
            summary = report['resources']['summary']
            self.assertEqual(summary['chrome']['memory_bytes']['median'], 20 * 1024**2)
            self.assertEqual(summary['workspace']['memory_bytes']['median'], 23 * 1024**2)
            self.assertEqual(summary['workspace']['cpu_percent']['peak'], 13)
            self.assertEqual(report['native_sessions'], ['harbor-native-chrome'])
            for snapshots in [[live, ''], [live, live.replace(identifier, 'b' * 64)],
                              [live.replace(str(self.root), '/other')], [live.replace('running', 'paused')],
                              [live.replace(identifier, 'invalid')], [live.replace('\tchrome', '\tclaude')]]:
                self.invoke('resources', paths=paths, error='resources')

    def test_application_operations_and_redaction(self):
        self.invoke('install', CONFIG)
        target = json.loads((self.root / 'claude-update.lock.json').read_text())['version']
        app = {'installed': True, 'version': target, 'present': True, 'running': False, 'recovery': False}
        state = {'apps': {'chrome': app, 'claude': app}, 'log': SECRET, 'busy': False, 'keyring': True, 'desktop_ready': True}
        actions = []

        def execute(*args, timeout=30):
            if args[0] != 'exec':
                return self.docker(*args, timeout=timeout)
            self.assertEqual(args[:5], ('exec', '-u', 'abc', 'sandbox-webtop', '/usr/bin/python3'))
            actions.append(args[6])
            if args[6] != 'status':
                self.assertTrue(json.loads(args[7]))
            return subprocess.CompletedProcess(args, 0, json.dumps(state), SECRET)

        with patch.object(harbor, 'docker', execute):
            self.assertEqual(self.invoke('app', paths=['update-claude'])['claude']['version'], target)
            self.assertEqual(actions, ['update-claude', 'status'])
            self.assertEqual(self.invoke('update', paths=['claude'])['steps'], ['update-claude'])
            app['version'] = '1.0'
            self.invoke('app', paths=['update-claude'], error='app_version')
            state['keyring'] = False
            self.invoke('app', paths=['install-claude'], error='keyring')
            self.invoke('stop')
            self.invoke('app', paths=['install-chrome'], error='offline')

    def rollback_fixture(self):
        self.invoke('install', CONFIG)
        self.invoke('stop')
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        saved = Path(folder.name).resolve() / 'snapshot'
        layer = self.root / rollback.LAYER
        status = layer / 'var/lib/dpkg/status'
        status.parent.mkdir(parents=True)
        status.write_text('Package: claude-desktop\nStatus: install ok installed\nVersion: 5.0\n')
        spec = json.loads((self.root / 'apps.lock.json').read_text())
        (layer / 'SHALAYER').write_text(spec['claude']['layer_digest'])
        self.invoke('backup', paths=[saved])
        status.write_text('incomplete update')
        marker = self.root / rollback.MARKER
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('recovery required')
        return saved, status, marker

    def test_rollback_keeps_new_data_and_old_layer(self):
        saved, status, marker = self.rollback_fixture()
        for name in ('projects/work', '.config/Claude/account', '.local/share/keyrings/login.keyring'):
            path = self.root / 'webtop-data' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('new data')
        self.states['webtop'] = 'running'
        self.invoke('app', paths=['rollback-claude', saved], error='online')
        self.states['webtop'] = 'exited'
        report = self.invoke('app', paths=['rollback-claude', saved])['rollback']
        self.assertEqual(report['version'], '5.0')
        self.assertIn('Version: 5.0', status.read_text())
        retained = self.root / report['retained']
        self.assertEqual((retained / 'previous/var/lib/dpkg/status').read_text(), 'incomplete update')
        self.assertEqual((retained / 'claude.updating').read_text(), 'recovery required')
        self.assertFalse(marker.exists())
        for name in ('projects/work', '.config/Claude/account', '.local/share/keyrings/login.keyring'):
            self.assertEqual((self.root / 'webtop-data' / name).read_text(), 'new data')
        self.assertEqual(self.actions[-1], 'stop')

    def test_rollback_rejects_drift_and_symlink(self):
        saved, status, marker = self.rollback_fixture()
        marker.unlink()
        marker.symlink_to(status)
        self.invoke('app', paths=['rollback-claude', saved], error='snapshot')
        marker.unlink()
        (saved / rollback.LAYER / 'SHALAYER').write_text('tampered')
        self.invoke('app', paths=['rollback-claude', saved], error='snapshot')
        self.assertEqual(status.read_text(), 'incomplete update')

    def test_rollback_switch_failure_auto_reverts(self):
        saved, status, marker = self.rollback_fixture()
        rename = Path.rename

        def fail_switch(path, target):
            if path == marker:
                raise OSError('simulated disk failure')
            return rename(path, target)

        with patch.object(Path, 'rename', fail_switch):
            self.invoke('app', paths=['rollback-claude', saved], error='input_or_io')
        self.assertFalse(rollback.pending(self.root).exists())
        self.assertEqual(status.read_text(), 'incomplete update')
        self.assertTrue(marker.exists())

    def test_interrupted_rollback_blocks_start_until_aborted(self):
        saved, status, marker = self.rollback_fixture()
        pending = rollback.pending(self.root)
        pending.mkdir()
        (self.root / rollback.LAYER).rename(pending / 'previous')
        marker.rename(pending / 'claude.updating')
        self.assertTrue(self.invoke('status')['rollback_pending'])
        self.invoke('start', error='rollback_pending')
        self.invoke('install', error='rollback_pending')
        self.invoke('app', paths=['abort-rollback'])
        self.assertFalse(pending.exists())
        self.assertEqual(status.read_text(), 'incomplete update')
        self.assertEqual(marker.read_text(), 'recovery required')

    def test_no_external_probe_after_failed_isolation(self):
        checks = {'shared_firewall_netns': False}
        verify.network_checks(checks, {}, self.fail)
        self.assertFalse(checks['network_probes_allowed'])

    def test_failed_proxy_is_not_a_successful_runtime_check(self):
        def probe(*args, **options):
            if 'curl' in args:
                raise RuntimeError('proxy unavailable')
            if 'iptables' in args:
                return next(counters)
            return 'timeout'
        counters = iter(['Chain OUTPUT (policy DROP 0 packets, 0 bytes)', 'Chain OUTPUT (policy DROP 1 packets, 60 bytes)'])
        checks = {'shared_firewall_netns': True}
        verify.network_checks(checks, {}, probe)
        self.assertFalse(checks['proxy_returns_public_ipv4'])
        self.assertTrue(checks['direct_public_blocked'])
