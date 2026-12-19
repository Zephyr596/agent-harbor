import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import verify
import harbor


IPV4 = '''-P OUTPUT DROP
-A OUTPUT -p udp -m udp --dport 53 -j REJECT --reject-with icmp-port-unreachable
-A OUTPUT -p tcp -m tcp --dport 53 -j REJECT --reject-with icmp-port-unreachable
-A OUTPUT -d 127.0.0.11/32 -j REJECT --reject-with icmp-port-unreachable
-A OUTPUT -o lo -j ACCEPT
-A OUTPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
-A OUTPUT -d 192.0.2.10/32 -p tcp -m tcp --dport 28443 -j ACCEPT
'''
IPV6 = '-P OUTPUT DROP\n'
ENV = {'EGRESS_SERVER_IP': '192.0.2.10', 'EGRESS_SERVER_PORT': '28443'}
PRIVATE = ['0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16', '172.16.0.0/12',
           '192.0.0.0/24', '192.168.0.0/16', '198.18.0.0/15', '224.0.0.0/4', '240.0.0.0/4']
DIRECT_IPV4 = '\n'.join(
    ['-P OUTPUT DROP', '-A OUTPUT -d 192.0.2.53/32 -p tcp -m tcp --dport 53 -j ACCEPT']
    + IPV4.splitlines()[1:-1]
    + [f'-A OUTPUT -d {network} -j REJECT --reject-with icmp-port-unreachable' for network in PRIVATE]
    + ['-A OUTPUT -p tcp -j ACCEPT']) + '\n'
DIRECT_ENV = {'EGRESS_MODE': 'direct', 'EGRESS_SERVER_IP': '', 'EGRESS_SERVER_PORT': '28443',
              'DNS_UPSTREAM_IP': '192.0.2.53', 'DNS_UPSTREAM_PORT': '53'}


class FirewallPolicy(unittest.TestCase):
    def test_expected_rule_variants(self):
        self.assertTrue(verify.firewall_matches(ROOT, ENV, IPV4, IPV6))
        alternate = IPV4.replace('RELATED,ESTABLISHED', 'ESTABLISHED,RELATED').replace(' --reject-with icmp-port-unreachable', '')
        self.assertTrue(verify.firewall_matches(ROOT, ENV, alternate, IPV6))

    def test_rule_drift(self):
        lines = IPV4.splitlines()
        for rules in [lines[:index] for index in range(len(lines))] + [
                lines[:3] + [lines[4], lines[3]] + lines[5:],
                lines + ['-A OUTPUT -j RETURN'],
                [line.replace('28443', '284430') for line in lines],
                [line.replace('192.0.2.10', '192.0.2.11') for line in lines],
                [line.replace('127.0.0.11/32', '127.0.0.0/8') for line in lines],
                [line.replace('ctstate RELATED', 'ctstate NEW,RELATED') for line in lines]]:
            with self.subTest(rules=rules):
                self.assertFalse(verify.firewall_matches(ROOT, ENV, '\n'.join(rules), IPV6))
        self.assertFalse(verify.firewall_matches(ROOT, ENV, IPV4, IPV6 + '-A OUTPUT -j ACCEPT\n'))

    def test_direct_mode_rules(self):
        self.assertTrue(verify.firewall_matches(ROOT, DIRECT_ENV, DIRECT_IPV4, IPV6))
        self.assertFalse(verify.firewall_matches(ROOT, DIRECT_ENV, IPV4, IPV6))
        self.assertFalse(verify.firewall_matches(ROOT, ENV, DIRECT_IPV4, IPV6))
        self.assertFalse(verify.firewall_matches(ROOT, DIRECT_ENV, DIRECT_IPV4, IPV6 + '-A OUTPUT -j ACCEPT\n'))
        self.assertFalse(verify.firewall_matches(ROOT, DIRECT_ENV | {'EGRESS_MODE': 'other'}, DIRECT_IPV4, IPV6))
        lines = DIRECT_IPV4.splitlines()
        for rules in [lines[:index] for index in range(len(lines))] + [
                [line for line in lines if '100.64.0.0/10' not in line],
                [line for line in lines if '192.168.0.0/16' not in line],
                lines + ['-A OUTPUT -p udp -j ACCEPT'],
                [line.replace('-p tcp -j ACCEPT', '-j ACCEPT') for line in lines],
                [line.replace('192.0.2.53', '192.0.2.54') for line in lines],
                lines[:1] + lines[2:5] + lines[1:2] + lines[5:]]:
            with self.subTest(rules=rules):
                self.assertFalse(verify.firewall_matches(ROOT, DIRECT_ENV, '\n'.join(rules), IPV6))

    def test_firewall_scripts_share_private_ranges(self):
        for name in ('start.sh', 'check.sh'):
            text = (ROOT / 'firewall' / name).read_text()
            listed = text.split('for network in ', 1)[1].split('; do', 1)[0].replace('\\\n', ' ').split()
            self.assertEqual(listed, PRIVATE, name)

    def test_required_checks_follow_egress_mode(self):
        self.assertEqual(verify.egress_required({}), ['proxy_returns_public_ipv4', 'direct_public_blocked', 'direct_drop_observed'])
        self.assertEqual(verify.egress_required({'EGRESS_MODE': 'direct', 'EXPECTED_EGRESS_IP': '192.0.2.9'}),
                         ['proxy_returns_public_ipv4', 'private_networks_rejected', 'expected_public_egress'])


class LocalDiagnostics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / 'config').mkdir()
        (self.root / 'firewall').symlink_to(ROOT / 'firewall')
        for name in ('sing-box.template.json', 'sing-box.direct.template.json'):
            (self.root / 'config' / name).write_bytes((ROOT / 'config' / name).read_bytes())
        target = self.root / '.env'
        target.write_text((ROOT / '.env.example').read_text().replace('EGRESS_MODE=direct', 'EGRESS_MODE=shadowsocks')
                          .replace('EGRESS_SERVER_IP=\n', 'EGRESS_SERVER_IP=' + ENV['EGRESS_SERVER_IP'] + '\n')
                          .replace('SS_PASSWORD=\n', 'SS_PASSWORD=AAAAAAAAAAAAAAAAAAAAAA==\n'))
        target.chmod(0o600)
        self.env = verify.read_env(target)
        proxy = self.root / 'config/sing-box.json'
        proxy.write_text(verify.render(self.root, self.env))
        proxy.chmod(0o600)
        self.containers = {}
        for service in verify.SERVICES:
            labels = {'com.docker.compose.project': 'browser-sandbox', 'com.docker.compose.service': service,
                      'com.docker.compose.project.working_dir': str(self.root)}
            self.containers['sandbox-' + service] = {
                'Id': service, 'HostConfig': {'NetworkMode': 'container:firewall', 'Privileged': False},
                'Config': {'Labels': labels}, 'State': {'Running': True}, 'Mounts': []}
        self.firewall, self.proxy, self.desktop = self.containers.values()
        self.firewall['State']['Health'] = {'Status': 'healthy'}
        self.firewall['HostConfig'].update(NetworkMode='browser-sandbox_default', CapAdd=['NET_ADMIN'], CapDrop=['ALL'])
        self.firewall['NetworkSettings'] = {'Ports': {'3001/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '3001'}]}}
        self.proxy['Mounts'] = [{'Source': str(proxy), 'Destination': '/etc/sing-box/config.json', 'RW': False}]
        self.proxy['Config']['Image'] = self.env['SINGBOX_IMAGE']
        self.desktop['Config'].update(Image=self.env['WEBTOP_IMAGE'], Env=['DISABLE_SUDO=true'])
        self.desktop['HostConfig'].update(CapDrop=['CAP_NET_ADMIN', 'CAP_NET_RAW'], SecurityOpt=['no-new-privileges:true'])
        self.desktop['Mounts'] = [{'Source': str(self.root / 'webtop-data'), 'Destination': '/config', 'RW': True}]
        self.desktop_ns = 'net:[42]'
        self.proot_status = 0
        self.calls = []

    def prepare_native_start(self):
        for item in self.containers.values():
            item['HostConfig']['RestartPolicy'] = {'Name': 'no'}
            item['State'].update(Running=False, Status='exited')
        self.firewall['HostConfig']['PortBindings'] = self.firewall['NetworkSettings']['Ports']
        self.firewall['NetworkSettings']['Ports'] = {}
        self.desktop['Config']['Env'].append('FILE_MANAGER_PATH=/config/projects')
        for target, source in verify.offline.project_mounts(self.root, create=True).items():
            self.desktop['Mounts'].append({'Source': str(source), 'Destination': target, 'RW': True, 'Type': 'bind'})

    def boot_command(self, action, *args):
        self.calls.append((action, *args))
        output = ''
        if action == 'inspect':
            output = json.dumps([self.containers[name] for name in args])
        elif action == 'start':
            self.containers['sandbox-' + args[0]]['State'].update(Running=True, Status='running')
            if args[0] == 'firewall':
                self.firewall['NetworkSettings']['Ports'] = self.firewall['HostConfig']['PortBindings']
        else:
            self.assertEqual(action, 'exec')
            output = IPV4 if args[1] == 'iptables' else IPV6
        return subprocess.CompletedProcess([], 0, output)

    def native_start(self):
        with patch.object(harbor, 'ROOT', self.root), patch.object(harbor, 'docker', self.boot_command):
            harbor.start_native(self.env)

    def test_native_firewall_ready_before_any_dependent_service(self):
        self.prepare_native_start()
        self.firewall['State']['Health']['Status'] = 'starting'
        with patch.object(harbor.time, 'sleep', side_effect=lambda seconds: self.firewall['State']['Health'].update(Status='healthy')):
            self.native_start()
        self.assertEqual([args[-1] if args[0] == 'start' else args[2] for args in self.calls if args[0] != 'inspect'],
                         ['firewall', 'iptables', 'ip6tables', 'singbox', 'iptables', 'ip6tables', 'webtop'])

    def test_native_unhealthy_or_changed_rules_prevent_desktop(self):
        self.prepare_native_start()
        self.firewall['State']['Health']['Status'] = 'unhealthy'
        with self.assertRaises(harbor.Failure) as failure:
            self.native_start()
        self.assertEqual(failure.exception.code, 'native_firewall')
        self.assertFalse(self.proxy['State']['Running'])
        self.firewall['State']['Health']['Status'] = 'healthy'
        with patch.object(verify, 'firewall_matches', side_effect=[True, False]), self.assertRaises(harbor.Failure):
            self.native_start()
        self.assertTrue(self.proxy['State']['Running'])
        self.assertFalse(self.desktop['State']['Running'])

    def test_native_refuses_unexpected_live_binding(self):
        self.prepare_native_start()
        self.firewall['State'].update(Running=True, Status='running')
        self.firewall['NetworkSettings']['Ports'] = {'3001/tcp': [{'HostIp': '0.0.0.0', 'HostPort': '3001'}]}
        with self.assertRaises(harbor.Failure) as failure:
            self.native_start()
        self.assertEqual(failure.exception.code, 'native_policy')
        self.assertFalse(self.proxy['State']['Running'])

    def test_native_refuses_replaced_proxy(self):
        self.prepare_native_start()
        def replace(*args):
            self.proxy['Id'] = 'other'
            return True

        with patch.object(verify, 'firewall_matches', side_effect=replace), self.assertRaises(harbor.Failure):
            self.native_start()
        self.assertFalse(self.desktop['State']['Running'])

    def test_refuse_auto_restart_or_non_loopback_before_start(self):
        self.prepare_native_start()
        for item in self.containers.values():
            with patch.dict(item['HostConfig']['RestartPolicy'], Name='unless-stopped'), self.assertRaises(harbor.Failure):
                self.native_start()
        self.firewall['HostConfig']['PortBindings']['3001/tcp'][0]['HostIp'] = '0.0.0.0'
        with self.assertRaises(harbor.Failure):
            self.native_start()
        self.assertTrue(all(command[0] == 'inspect' for command in self.calls))

    def response(self, args, **kwargs):
        if args[0] == 'sh':
            return self.shell(args, **kwargs)
        self.calls.append(args)
        code = 0
        if 'inspect' in args:
            output = json.dumps([self.containers[args[-1]]])
        elif 'iptables' in args:
            output = IPV4
        elif 'ip6tables' in args:
            output = IPV6
        elif 'readlink' in args:
            output = self.desktop_ns if 'sandbox-webtop' in args else 'net:[42]'
        elif 'printenv' in args:
            output = 'Etc/UTC'
        elif 'cat' in args:
            output = 'NoNewPrivs:\t1\n'
        elif args[-2:] == ['/config/.local/bin/proot', '/bin/true']:
            code, output = self.proot_status, ''
        elif args[-1] == 'true':
            code, output = 1, ''
        elif 'test' in args:
            output = ''
        elif args[0] == 'curl':
            self.assertEqual(args[-1], 'https://127.0.0.1:3001/')
            output = '200'
        elif args[0] == 'tailscale':
            output = json.dumps({'TCP': {'443': {'HTTPS': True}}, 'Web': {'node.example.ts.net:443': {
                'Handlers': {'/': {'Proxy': 'https+insecure://127.0.0.1:3001'}}}}})
        else:
            self.fail('Unexpected network or management command')
        return subprocess.CompletedProcess(args, code, output)

    def diagnostic(self, public, egress_only=False):
        checks = {}
        self.shell = subprocess.run
        with patch.object(subprocess, 'run', self.response):
            verify.runtime(self.root, checks, public, egress_only=egress_only)
        return checks

    def test_egress_without_serve_gates_probes_on_local_checks(self):
        with patch.object(verify, 'network_checks', wraps=verify.network_checks) as probe:
            self.desktop_ns = 'net:[99]'
            self.assertFalse(self.diagnostic(False, True)['network_probes_allowed'])
            probe.assert_called_once()
        self.assertFalse(any(args[0] == 'tailscale' for args in self.calls))

    def test_egress_probes_only_from_desktop_and_compares_expected_ip(self):
        calls = []

        def response(*args, **kwargs):
            if args == ('exec', 'sandbox-firewall', 'iptables', '-nvxL', 'OUTPUT'):
                return 'Chain OUTPUT (policy DROP 2 packets, 120 bytes)'
            calls.append(args)
            self.assertEqual(args[:4], ('exec', '-u', 'abc', 'sandbox-webtop'))
            if 'curl' in args:
                self.assertEqual(args[args.index('-x') + 1], 'http://127.0.0.1:2080')
                return '192.0.2.10'
            return 'reachable'

        checks = {}
        verify.network_checks(checks, {'EXPECTED_EGRESS_IP': '192.0.2.11'}, response)
        self.assertEqual(len(calls), 2)
        self.assertFalse(checks['proxy_returns_public_ipv4'])
        self.assertFalse(checks['expected_public_egress'])
        self.assertFalse(checks['direct_public_blocked'])

    def test_direct_mode_probes_private_rejection_not_public_block(self):
        for outcome, expected in [('rejected', True), ('reachable', False), ('other', False)]:
            calls = []

            def response(*args, **kwargs):
                calls.append(args)
                self.assertEqual(args[:4], ('exec', '-u', 'abc', 'sandbox-webtop'))
                return '192.0.2.10' if 'curl' in args else outcome

            checks = {}
            verify.network_checks(checks, {'EGRESS_MODE': 'direct'}, response)
            self.assertEqual(checks['private_networks_rejected'], expected)
            self.assertNotIn('direct_public_blocked', checks)
            self.assertIn('10.255.255.1', calls[1][-1])
            self.assertFalse(any('iptables' in call for call in calls))

    def test_direct_block_requires_timeout_and_new_output_drops(self):
        for outcome, count, expected in [('timeout', 5, True), ('timeout', 4, False), ('timeout', 0, False),
                                         ('reachable', 5, False), ('blocked', 5, False), ('error', 5, False)]:
            counts = iter([4, count])

            def response(*args, **kwargs):
                if 'curl' in args:
                    return '192.0.2.10'
                if 'iptables' in args:
                    return f'Chain OUTPUT (policy DROP {next(counts)} packets, 120 bytes)'
                self.assertEqual(args[:4], ('exec', '-u', 'abc', 'sandbox-webtop'))
                if outcome == 'error':
                    raise RuntimeError('No route')
                return outcome

            checks = {}
            verify.network_checks(checks, {}, response)
            self.assertIs(checks['direct_public_blocked'], expected, (outcome, count))

    def test_missing_drop_policy_skips_direct_attempt(self):
        def response(*args, **kwargs):
            if 'curl' in args:
                return '192.0.2.10'
            self.assertIn('iptables', args)
            return 'Chain OUTPUT (policy ACCEPT 2 packets, 120 bytes)'

        checks = {}
        verify.network_checks(checks, {}, response)
        self.assertFalse(checks['direct_public_blocked'])
        self.assertFalse(checks['direct_drop_observed'])

    def test_local_never_probes_public_or_serve(self):
        checks = self.diagnostic(False)
        self.assertTrue(all(checks.values()), checks)
        self.assertNotIn('proxy_returns_public_ipv4', checks)
        self.assertFalse(any(args[0] == 'tailscale' for args in self.calls))

    def test_desktop_can_stream_without_working_proot(self):
        self.proot_status = 1
        checks = self.diagnostic(False)
        self.assertTrue(checks['desktop_https'])
        self.assertFalse(checks['ready_proot'])

    def test_wrong_deployment_never_executes(self):
        self.desktop['Config']['Labels']['com.docker.compose.project.working_dir'] = '/other'
        self.assertFalse(self.diagnostic(True)['deployment_identity'])
        self.assertTrue(all('inspect' in args for args in self.calls))

    def test_unhealthy_firewall_disables_public_probes(self):
        self.firewall['State']['Health']['Status'] = 'starting'
        checks = self.diagnostic(True)
        self.assertFalse(checks['firewall_healthy'])
        self.assertFalse(checks['network_probes_allowed'])

    def test_live_namespace_differs_from_declared(self):
        self.desktop_ns = 'net:[99]'
        checks = self.diagnostic(True)
        self.assertTrue(checks['shared_firewall_netns'])
        self.assertFalse(checks['live_desktop_netns'])
        self.assertFalse(checks['network_probes_allowed'])

    def test_unexpected_route_and_mount(self):
        config = self.root / 'config/sing-box.json'
        settings = json.loads(config.read_text())
        settings['route']['final'] = 'other'
        config.write_text(json.dumps(settings))
        self.proxy['Mounts'][0]['RW'] = True
        checks = self.diagnostic(True)
        self.assertFalse(checks['private_proxy_mount'])
        self.assertFalse(checks['dns_no_fallback'])
        self.assertFalse(checks['network_probes_allowed'])
