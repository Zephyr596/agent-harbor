import hashlib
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
import bundle_check
import fetch_images
import native_apps
import offline
import package_release
import probe_host


class PortableBundle(unittest.TestCase):
    def test_local_plan_stops_before_using_unverified_sources_or_unsupported_hosts(self):
        with patch.object(bundle_check, 'download_plan') as download, patch.object(subprocess, 'run', side_effect=AssertionError):
            with patch.object(package_release, 'public_files', return_value=[]):
                result = probe_host.local_plan(ROOT)
                self.assertEqual(result['blockers'], ['source_unconfirmed'])
                self.assertFalse(result['source_verified'])
            with patch.object(probe_host.platform, 'system', return_value='Linux'):
                result = probe_host.local_plan(ROOT)
                self.assertEqual(result['blockers'], ['unsupported_local_platform'])
                self.assertEqual(result['next'], 'stop')
            download.assert_not_called()

    def test_local_plan_selects_native_bundle_and_requires_final_verification(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(probe_host, 'mac_experiment', return_value={'blockers': []}), \
                patch.object(probe_host.os, 'access', return_value=True), patch.object(probe_host, 'wsl_executable', return_value=True), \
                patch.object(probe_host.importlib.util, 'find_spec', return_value=True), \
                patch.object(subprocess, 'run', side_effect=AssertionError), patch.object(subprocess, 'Popen', side_effect=AssertionError):
            folder = Path(temp).resolve()
            for system, machine, arch, profile, diagnostic in (
                    ('Windows', 'AMD64', 'amd64', 'chrome', 'Harbor.cmd --check'),
                    ('Darwin', 'arm64', 'arm64', 'desktop', 'mac/Harbor.command diagnose')):
                with patch.object(probe_host.platform, 'system', return_value=system), \
                        patch.object(probe_host.platform, 'machine', return_value=machine), \
                        patch.object(Path, 'home', return_value=folder), \
                        patch.object(bundle_check.shutil, 'disk_usage', return_value=Mock(free=32 * 1024**3)), \
                        patch.object(bundle_check, 'verified_files') as verify:
                    first = probe_host.local_plan()
                    self.assertEqual(first['blockers'], [])
                    self.assertTrue(first['ok'])
                    self.assertEqual(first['next'], 'download_bundle')
                    self.assertEqual(first['bundle']['estimated_bytes'], first['bundle']['bytes'])
                    self.assertFalse(Path(first['bundle']['suggested_folder']).exists())
                    result = probe_host.local_plan(folder)
                    self.assertEqual(result['next'], 'download_bundle')
                    self.assertEqual(result['bundle']['arch'], arch)
                    self.assertIn('chrome', result['bundle']['missing'])
                    self.assertNotIn(temp, json.dumps(result))
                    verify.assert_not_called()
                    with patch.object(bundle_check, 'download_plan', return_value=dict(space_ok=True, missing={}, recoverable=0, estimated_bytes=0)):
                        result = probe_host.local_plan(folder)
                        verify.assert_called_once_with(folder, arch, profile)
                        self.assertEqual(result['next'], diagnostic)
                        self.assertTrue(result['bundle']['verified'])
                        self.assertFalse(result['engine_checked'] or result['deployment'])
                        verify.side_effect = bundle_check.InvalidBundle('base')
                        self.assertEqual(probe_host.local_plan(folder)['blockers'], ['bundle_base'])
            self.assertEqual(list(folder.iterdir()), [])

    def test_mac_plan_reserves_creation_space_on_shared_disk(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(probe_host.platform, 'system', return_value='Darwin'), \
                patch.object(probe_host.platform, 'machine', return_value='arm64'), \
                patch.object(probe_host, 'mac_experiment', return_value={'blockers': []}), \
                patch.object(Path, 'home', return_value=Path(temp)), \
                patch.object(probe_host.shutil, 'disk_usage', return_value=Mock(free=16 * 1024**3)):
            result = probe_host.local_plan()
            self.assertTrue(result['bundle']['space_ok'])
            self.assertIn('creation_disk_after_download', result['blockers'])

    def test_windows_local_plan_does_not_require_host_docker_or_start_wsl(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(Path, 'home', return_value=Path(temp)), \
                patch.object(probe_host.platform, 'system', return_value='Windows'), \
                patch.object(probe_host.platform, 'machine', return_value='AMD64'), \
                patch.object(probe_host.importlib.util, 'find_spec', return_value=None), \
                patch.object(probe_host, 'wsl_executable', return_value=None), \
                patch.object(probe_host.shutil, 'disk_usage', return_value=Mock(free=32 * 1024**3)), \
                patch.object(probe_host.shutil, 'which', side_effect=AssertionError):
            result = probe_host.local_plan()
            self.assertEqual(result['blockers'], ['tk_missing', 'wsl_missing'])
            self.assertGreater(result['bundle']['estimated_bytes'], 0)
            self.assertFalse(result['ok'])

    def test_download_plans_are_offline_and_profile_specific(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(subprocess, 'run', side_effect=AssertionError), \
                patch.object(bundle_check.shutil, 'disk_usage', return_value=Mock(free=4 * 1024**3)):
            folder = Path(directory)
            for arch, profile, count, size in [('amd64', 'chrome', 35, 1757438387), ('arm64', 'desktop', 42, 1415587560)]:
                plan = bundle_check.download_plan(folder, arch, profile)
                self.assertEqual(plan['files'], count)
                self.assertEqual(plan['estimated_bytes'], size)
                self.assertEqual(plan['bytes'], size)
                self.assertEqual(sum(plan['missing'].values()), count)
                self.assertEqual('keyring' in plan['missing'], arch == 'arm64')
                self.assertTrue(plan['space_ok'])
                self.assertNotIn(str(folder), json.dumps(plan))
                self.assertEqual(list(folder.iterdir()), [])

    def test_partial_estimate_never_certifies_or_publishes_file(self):
        data = b't' * 8388608
        expected = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as directory, patch.object(bundle_check, 'applications',
                return_value=[('chrome', expected, len(data))]):
            folder = Path(directory)
            partial = folder / (expected + '.partial')
            initial = bundle_check.download_plan(folder, 'amd64', 'chrome')
            partial.write_bytes(data[:1234])
            plan = bundle_check.download_plan(folder, 'amd64', 'chrome')
            self.assertEqual(plan['estimated_bytes'], initial['estimated_bytes'] - 1234)
            self.assertIn('chrome', plan['missing'])
            partial.write_bytes(b'x' * len(data))
            self.assertEqual(bundle_check.download_plan(folder, 'amd64', 'chrome'), initial)
            partial.write_bytes(data)
            plan = bundle_check.download_plan(folder, 'amd64', 'chrome')
            self.assertEqual(plan['recoverable'], 1)
            self.assertNotIn('chrome', plan['missing'])
            self.assertEqual(list(folder.iterdir()), [partial])

    def test_space_or_foreign_file_blocks_before_transfer(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(subprocess, 'run', side_effect=AssertionError), \
                patch.object(bundle_check.shutil, 'disk_usage', return_value=Mock(free=1)):
            folder = Path(directory)
            plan = bundle_check.download_plan(folder, 'arm64', 'desktop')
            self.assertFalse(plan['space_ok'])
            self.assertIn('Not enough space', bundle_check.download_summary(plan))
            with self.assertRaisesRegex(ValueError, 'Insufficient space'):
                fetch_images.prepare_bundle(folder)
            (folder / 'private').write_text('do not read')
            with self.assertRaisesRegex(bundle_check.InvalidBundle, 'directory'):
                bundle_check.download_plan(folder, 'amd64', 'base')

    def test_token_only_requested_for_missing_bytes(self):
        data = b'a' * 8388608
        expected = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as directory, patch.object(subprocess, 'check_output') as token, \
                patch.object(subprocess, 'run') as transfer:
            acquire = fetch_images.registry_token('example/image')
            target = Path(directory) / expected
            partial = target.with_suffix('.partial')
            partial.write_bytes(data)
            partial.chmod(0o600)
            for _ in range(2):
                fetch_images.download('https://example.invalid', target, expected, acquire, len(data))
            token.assert_not_called()
            transfer.assert_not_called()
            self.assertEqual(target.read_bytes(), data)
            token.return_value = b'{"token":"synthetic"}'
            self.assertEqual(acquire(), 'synthetic')
            self.assertEqual(acquire(), 'synthetic')
            token.assert_called_once()

    def test_resume_large_download_with_competing_writer(self):
        data = bytes(range(256)) * 32768
        expected = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / '中文 文件'
            folder.mkdir()
            target = folder / expected
            target.write_bytes(b'previous')
            partial = target.with_suffix('.partial')

            def transfer(command, **kwargs):
                self.assertEqual(command[command.index('--continue-at') + 1], '-')
                self.assertEqual(command[command.index('--max-filesize') + 1], str(len(data)))
                self.assertEqual(Path(command[-2]), partial)
                with self.assertRaises(OSError), fetch_images.partial_file(target, expected, len(data)):
                    self.fail('Second writer entered')
                with partial.open('ab') as stream:
                    if stream.tell() == 0:
                        stream.write(data[:12345])
                        return subprocess.CompletedProcess(command, 28)
                    self.assertEqual(stream.tell(), 12345)
                    stream.write(data[12345:])
                return subprocess.CompletedProcess(command, 0)

            with patch.object(subprocess, 'run', side_effect=transfer):
                with self.assertRaises(subprocess.CalledProcessError):
                    fetch_images.download('https://example.invalid', target, expected, size=len(data))
                self.assertEqual(target.read_bytes(), b'previous')
                self.assertEqual(partial.read_bytes(), data[:12345])
                fetch_images.download('https://example.invalid', target, expected, size=len(data))
            self.assertEqual(target.read_bytes(), data)
            self.assertFalse(partial.exists())

    def test_resume_refusal_and_failed_integrity_preserve_old_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / ('a' * 64)
            target.write_bytes(b'previous')
            partial = target.with_suffix('.partial')
            for code in (33, 36, 0):
                partial.write_bytes(b'partial')
                partial.chmod(0o600)
                failure = fetch_images.ResumeRefused if code else ValueError
                with patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], code)), self.assertRaises(failure):
                    fetch_images.download('https://example.invalid', target, target.name, size=8388608)
                self.assertFalse(partial.exists())
                self.assertEqual(target.read_bytes(), b'previous')
            os.link(target, partial)
            with patch.object(subprocess, 'run') as run, self.assertRaises(ValueError):
                fetch_images.download('https://example.invalid', target, target.name, size=8388608)
            run.assert_not_called()

    def test_webtop_retry_uses_same_digest_on_ghcr(self):
        path = '/v2/linuxserver/webtop/blobs/sha256:' + 'a' * 64
        target = Path('a' * 64)
        failure = subprocess.CalledProcessError(22, ['curl'], output='429')
        with patch.object(fetch_images, 'download', side_effect=[failure, None]) as download, \
                patch.object(fetch_images.time, 'sleep') as sleep:
            fetch_images.download_retry('https://lscr.io' + path, target, target.name, size=100)
        self.assertEqual([call.args[:3] for call in download.call_args_list],
                         [(host + path, target, target.name) for host in ('https://lscr.io', 'https://ghcr.io')])
        sleep.assert_called_once_with(1)

    def test_download_retry_leaves_hard_errors_visible(self):
        for failure in (subprocess.CalledProcessError(22, ['curl'], output='404'),
                        fetch_images.ResumeRefused('range'), ValueError('digest')):
            with self.subTest(failure=failure), patch.object(fetch_images, 'download', side_effect=failure) as download, \
                    patch.object(fetch_images.time, 'sleep') as sleep, self.assertRaises(type(failure)):
                fetch_images.download_retry('https://example.invalid', Path('a'), 'a' * 64)
            download.assert_called_once()
            sleep.assert_not_called()

    def test_missing_bundle_is_read_only_and_redacted(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'private name'
            for arch, profile in [('arm64', 'desktop'), ('amd64', 'chrome')]:
                result = subprocess.run([sys.executable, ROOT / 'tools/bundle_check.py', '--arch', arch, folder],
                                        capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stderr, b'')
                self.assertEqual(json.loads(result.stdout), dict(schema=1, arch=arch, profile=profile,
                                                                 ok=False, error='directory'))
                self.assertFalse(folder.exists())

    def test_arm64_requires_all_apps_and_keyring(self):
        def synthetic(name):
            return {'size': len(name), 'sha256': hashlib.sha256(name.encode()).hexdigest()}, ''

        with tempfile.TemporaryDirectory() as directory, patch.object(subprocess, 'run', side_effect=AssertionError), \
                patch.object(offline, 'validate', return_value=({}, {})), patch.object(native_apps, 'package', synthetic):
            folder = Path(directory)
            for component in ('chrome', 'claude', 'keyring'):
                with self.assertRaises(bundle_check.InvalidBundle) as failure:
                    bundle_check.verified_files(folder, 'arm64', 'desktop')
                self.assertEqual(failure.exception.component, component)
                if component != 'keyring':
                    spec, _ = native_apps.package(component)
                    (folder / spec['sha256']).write_bytes(component.encode())
            self.assertEqual(len(list(native_apps.keyring_packages())), 6)

    def test_failed_download_preserves_target_and_releases_stage(self):
        data = b'complete file'
        expected = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / expected
            target.write_bytes(b'previous')

            def transfer(command, **kwargs):
                Path(command[-2]).write_bytes(content)
                return subprocess.CompletedProcess(command, 0)

            with patch.object(subprocess, 'run', side_effect=transfer):
                content = b'invalid'
                with self.assertRaises(ValueError):
                    fetch_images.download('https://example.invalid', target, expected, size=len(data))
                self.assertEqual(target.read_bytes(), b'previous')
                content = data
                fetch_images.download('https://example.invalid', target, expected, size=len(data))
                self.assertEqual(target.read_bytes(), data)
                self.assertEqual(list(target.parent.iterdir()), [target])

    def test_wrong_platform_or_bad_digest_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            with self.assertRaises(bundle_check.InvalidBundle):
                bundle_check.verified_files(folder, 'amd64', 'desktop')
            values = bundle_check.read_env(ROOT / '.env.example')
            name = values['FIREWALL_BASE_IMAGE'].split('@sha256:')[1]
            (folder / name).write_text('damaged')
            with self.assertRaises(bundle_check.InvalidBundle) as failure:
                bundle_check.verified_files(folder, 'arm64', 'desktop')
            self.assertEqual(failure.exception.component, 'base')
