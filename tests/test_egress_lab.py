import io
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import check_egress_lab as lab
import harbor
import egress_fixture as fixture
import link_lab


class EgressTrial(unittest.TestCase):
    def test_unready_listener_stops_before_measurements(self):
        with patch.object(harbor, 'docker') as probe:
            probe.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, 'proxy client listener not ready'):
                lab.wait_listener('desktop', 'proxy client', '127.0.0.1', 2080, probe)
            self.assertEqual(probe.call_args.args[:3], ('exec', 'desktop', '/usr/bin/python3'))
            self.assertEqual(probe.call_args.args[-2:], ('127.0.0.1', '2080'))
            self.assertEqual(probe.call_count, 1)

    def test_link_peers_use_networkless_restricted_fixtures_only(self):
        for app in ('chrome', 'claude'):
            receiver = Path('/tmp/test-receiver')
            args = link_lab.arguments(app, 'test-image', receiver)
            self.assertEqual([value for value in args if value.startswith('--network')], ['--network=none'])
            for expected in ('--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges:true',
                             '--security-opt=seccomp=' + str(link_lab.native_session.PROFILE), '--pull=never'):
                self.assertIn(expected, args)
            self.assertEqual([value for value in args if value.startswith('type=bind')], [
                f'type=bind,src={source},dst={target},readonly' for target, source in
                (link_lab.native_session.link_files(app) | {link_lab.native_open.TARGETS[app][1]: receiver}).items()])
            self.assertNotIn('docker.sock', ' '.join(args))

    def test_links_require_native_guest_before_loading_images(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(lab, 'ROOT', Path(temp)), \
                patch.object(lab.platform, 'system', return_value='Linux'), patch.object(lab.os, 'getuid', return_value=1000), \
                patch.object(harbor.probe_host, 'is_wsl', return_value=False), patch.object(lab.os, 'umask'), \
                patch.object(lab.verify, 'integrity', return_value={'manifest_present': True}), \
                patch.object(sys, 'argv', ['trial', '--disposable-offline', temp, '--links-only']), \
                patch.object(lab.platform, 'machine', return_value='x86_64'), patch.object(lab, 'docker', return_value=''), \
                patch.object(lab.offline, 'load_images') as load:
            with self.assertRaisesRegex(ValueError, 'ARM64'):
                lab.main()
            load.assert_not_called()
            self.assertFalse((Path(temp) / '.harbor').exists())

    def test_counters_require_all_four_observations(self):
        rows = ['Chain OUTPUT (policy DROP 5 packets, 300 bytes)',
                '1 57 REJECT udp -- * * 0.0.0.0/0 0.0.0.0/0 udp dpt:53 reject-with icmp-port-unreachable',
                '2 120 REJECT tcp -- * * 0.0.0.0/0 0.0.0.0/0 tcp dpt:53 reject-with icmp-port-unreachable',
                '3 180 REJECT all -- * * 0.0.0.0/0 127.0.0.11 reject-with icmp-port-unreachable']
        self.assertEqual(lab.counters('\n'.join(rows)), {'drop': 5, 'tcp': 2, 'udp': 1, 'embedded': 3})
        for index in range(len(rows)):
            with self.assertRaises(ValueError):
                lab.counters('\n'.join(rows[:index] + rows[index + 1:]))
        with self.assertRaises(ValueError):
            lab.counters('\n'.join(rows + rows[1:]))

    def test_synthetic_dns_has_no_public_zone(self):
        header = struct.pack('!HHHHHH', 1234, 256, 1, 0, 0, 0)
        question = b'\x08baseline\x04test\0\0\x01\0\x01'
        with patch.object(sys, 'stdout', io.StringIO()):
            response = fixture.answer(header + question, lab.PROXY)
        self.assertEqual(response[:2], header[:2])
        self.assertEqual(response[-4:], socket.inet_aton(lab.ORIGIN))
        with self.assertRaises(ValueError):
            fixture.answer(header + question.replace(b'test', b'else'), lab.PROXY)

    def test_same_synthetic_key_and_tunneled_dns(self):
        values = lab.read_env(ROOT / '.env.example')
        values.update(EGRESS_MODE='shadowsocks', EGRESS_SERVER_IP=lab.PROXY, DNS_UPSTREAM_IP='192.0.2.11',
                      SS_PASSWORD='AAAAAAAAAAAAAAAAAAAAAA==')
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            lab.configurations(folder, values)
            server = json.loads((folder / 'server.json').read_text())
            client = json.loads((folder / 'client.json').read_text())
            self.assertEqual(server['inbounds'][0]['password'], client['outbounds'][0]['password'])
            self.assertEqual(client['dns']['servers'][0]['detour'], 'egress')
            self.assertEqual(client['outbounds'][0]['server'], lab.PROXY)

    def test_never_touch_installed_or_nonempty_environment(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(lab, 'ROOT', Path(temp)), \
                patch.object(lab.platform, 'system', return_value='Linux'), patch.object(lab.os, 'getuid', return_value=1000), \
                patch.object(harbor.probe_host, 'is_wsl', return_value=False), patch.object(lab.os, 'umask'), \
                patch.object(lab.verify, 'integrity', return_value={'manifest_present': True}), \
                patch.object(sys, 'argv', ['trial', '--disposable-offline', temp]), \
                patch.object(lab, 'docker', return_value='existing') as docker, patch.object(lab.offline, 'load_images') as load:
            for name in ('.env', 'webtop-data', '.harbor', 'native-data'):
                path = Path(temp) / name
                path.touch()
                with self.assertRaises(ValueError):
                    lab.main()
                path.unlink()
            docker.assert_not_called()
            with self.assertRaises(ValueError):
                lab.main()
            docker.assert_called_once_with('ps', '-aq')
            docker.side_effect = ['', 'existing-image']
            with self.assertRaises(ValueError):
                lab.main()
            docker.assert_called_with('image', 'ls', '-aq')
            load.assert_not_called()
