import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import offline
import fetch_images
import verify


class Offline(unittest.TestCase):
    def test_only_native_services_require_explicit_start(self):
        tags = dict.fromkeys(('firewall', 'singbox', 'webtop'), 'synthetic')
        with tempfile.TemporaryDirectory() as temp, patch.object(offline, 'desktop_mounts', return_value=[]):
            root = Path(temp)
            (root / '.harbor').mkdir()
            for arch, temporary in (('arm64', False), ('amd64', False), ('amd64', True)):
                def compose(*args, timeout):
                    services = json.loads(Path(args[1]).read_text())['services']
                    self.assertEqual(set(services), set(tags))
                    for spec in services.values():
                        self.assertEqual(spec.get('restart'), 'no' if arch == 'arm64' or temporary else None)
                    return subprocess.CompletedProcess(args, 0)

                offline.start_local(root, tags, compose, lambda step: None, arch, temporary=temporary)

    def test_resume_verified_blob_only_after_complete_digest(self):
        data = b'abcde123' * 1024**2
        expected = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / expected
            partial = target.with_suffix('.partial')
            target.write_bytes(b'previous')

            def transfer(args, **kwargs):
                self.assertIn('--continue-at', args)
                self.assertEqual(args[-2], str(partial))
                with partial.open('ab') as stream:
                    if stream.tell() == 0:
                        stream.write(data[:100])
                        return subprocess.CompletedProcess(args, 28)
                    self.assertEqual(stream.tell(), 100)
                    stream.write(data[100:])
                return subprocess.CompletedProcess(args, 0)

            with patch.object(subprocess, 'run', side_effect=transfer):
                with self.assertRaises(subprocess.CalledProcessError):
                    fetch_images.download('https://example.invalid', target, expected, size=len(data))
                self.assertEqual(target.read_bytes(), b'previous')
                self.assertEqual(partial.read_bytes(), data[:100])
                fetch_images.download('https://example.invalid', target, expected, size=len(data))
            self.assertFalse(partial.exists())
            self.assertEqual(target.read_bytes(), data)

    def test_reject_linked_partial(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / ('b' * 64)
            target.write_bytes(b'original')
            target.with_suffix('.partial').hardlink_to(target)
            with self.assertRaises(ValueError), patch.object(subprocess, 'run') as run:
                fetch_images.download('https://example.invalid', target, target.name, size=10**7)
            run.assert_not_called()
            self.assertEqual(target.read_bytes(), b'original')

    def test_native_pins_are_disjoint(self):
        index = {'manifests': [{'platform': {'os': 'linux', 'architecture': arch}} for arch in ('amd64', 'arm64')]}
        self.assertEqual(offline.manifest(index, 'arm64'), index['manifests'][1])
        with self.assertRaises(ValueError):
            offline.manifest(index, 'unknown')
        for service, identity in offline.ARM_MANIFESTS.items():
            self.assertTrue(offline.matches(service, identity, 'arm64'))
            self.assertFalse(offline.matches(service, identity))
            self.assertFalse(offline.matches(service, offline.IMAGES[service][1], 'arm64'))

    def test_never_overwrite_another_architecture(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(fetch_images, 'fetch') as fetch:
            folder = Path(temp)
            name = next(iter(offline.PACKAGES))
            (folder / name).write_bytes(b'original')
            with patch.object(offline, 'digest', return_value=offline.PACKAGES[name]):
                with self.assertRaisesRegex(ValueError, 'architecture'):
                    fetch_images.prepare_bundle(folder, architecture='arm64')
            fetch.assert_not_called()
            self.assertEqual((folder / name).read_bytes(), b'original')

    @patch('verify.platform.machine', return_value='x86_64')
    def test_pins_and_architecture(self, machine):
        selected = {'platform': {'os': 'linux', 'architecture': 'amd64'}}
        other = {'platform': {'os': 'linux', 'architecture': 'arm64'}}
        self.assertEqual(offline.manifest({'manifests': [other, selected]}), selected)
        for entries in ([other], [selected, selected]):
            with self.assertRaises(ValueError):
                offline.manifest({'manifests': entries})
        container = {'Config': {'Image': 'agent-harbor/webtop:' + 'a' * 32}}
        env = {'WEBTOP_IMAGE': 'test'}
        for identity in (offline.IMAGES['webtop'][1], offline.MANIFESTS['webtop']):
            container['Image'] = identity
            self.assertTrue(verify.pinned_image('webtop', container, env))
        container['Image'] = offline.MANIFESTS['singbox']
        self.assertFalse(verify.pinned_image('webtop', container, env))
        container['Image'] = offline.ARM_MANIFESTS['webtop']
        self.assertFalse(verify.pinned_image('webtop', container, env))
        machine.return_value = 'aarch64'
        with patch('verify.platform.system', return_value='Linux'):
            self.assertTrue(verify.pinned_image('webtop', container, env))
            container['Image'] = offline.MANIFESTS['webtop']
            self.assertFalse(verify.pinned_image('webtop', container, env))

    def test_changed_blob_and_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            target = folder / 'blob'
            target.write_bytes(b'good')
            expected = hashlib.sha256(b'good').hexdigest()
            self.assertEqual(offline.verified(folder, 'blob', expected), target)
            (folder / 'link').symlink_to(target)
            with self.assertRaises(ValueError):
                offline.verified(folder, 'link', expected)
            target.write_bytes(b'bad')
            with self.assertRaises(ValueError):
                offline.verified(folder, 'blob', expected)

    def test_no_network_or_build(self):
        actions = []

        def docker(*args, timeout):
            actions.append(args[0])
            output = '0'
            if args[0] == 'load':
                with tarfile.open(args[-1]) as bundle:
                    index = json.load(bundle.extractfile('index.json'))
                    self.assertEqual(len(index['manifests']), 3)
            if args[0] == 'image':
                output = offline.MANIFESTS[args[-1].split('/')[1].split(':')[0]]
            if args[0] == 'create':
                self.assertIn('--network=none', args)
                self.assertIn('--pull=never', args)
            return subprocess.CompletedProcess(args, 0, output)

        def compose(*args, timeout):
            services = json.loads(Path(args[1]).read_text())['services']
            self.assertEqual(set(services), {'webtop', 'singbox', 'firewall'})
            self.assertTrue(all(item['pull_policy'] == 'never' for item in services.values()))
            self.assertIn('--no-build', args)
            self.assertEqual(args[args.index('--pull') + 1], 'never')
            actions.append('up')
            return subprocess.CompletedProcess(args, 0)

        descriptors = {name: {} for name in offline.IMAGES}
        with tempfile.TemporaryDirectory() as temp, patch.object(offline, 'PACKAGES', {}), \
                patch.object(offline, 'validate', return_value=(descriptors, {})):
            root = Path(temp)
            (root / '.harbor').mkdir()
            (root / 'firewall').symlink_to(ROOT / 'firewall')
            offline.install(root, root, {}, docker, compose, lambda step: None)
            self.assertEqual(actions[-2:], ['rm', 'up'])
            self.assertNotIn('pull', actions)
            self.assertEqual(list((root / '.harbor').iterdir()), [])
