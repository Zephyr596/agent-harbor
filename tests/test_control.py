import http.client
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import control
from package_release import public_files


class JobState(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / '.harbor').mkdir(mode=0o700)

    def test_interrupted_is_not_replayed(self):
        jobs = control.Jobs(self.root, ['install'])
        key = 'a' * 32
        self.assertEqual(jobs.submit(key, 'install')[1]['error'], 'init_required')
        jobs.record({'id': key, 'operation': 'install', 'events': []}, 'running', step='pull')
        with patch.object(subprocess, 'Popen', side_effect=AssertionError('unexpected retry')):
            recovered = control.Jobs(self.root, ['install'])
            status, report = recovered.submit(key, 'install')
        self.assertEqual(status, 200)
        self.assertEqual(report['state'], 'interrupted')
        self.assertEqual(report['events'][0]['step'], 'pull')
        self.assertEqual(report['error'], 'control_restarted')

    def test_exclusive_worker(self):
        jobs = control.Jobs(self.root, [])
        gate = threading.Event()
        with patch.object(jobs, 'execute', lambda job: gate.wait(timeout=3)):
            try:
                self.assertEqual(jobs.submit('1' * 32, 'static')[0], 202)
                self.assertEqual(jobs.submit('2' * 32, 'status')[0], 409)
                self.assertEqual(jobs.submit('1' * 32, 'static')[0], 200)
            finally:
                gate.set()
                jobs.worker.join()

    def test_worker_holds_lease_and_filters_progress(self):
        script = self.root / 'harbor'
        script.write_text('''import json, sys, time
from pathlib import Path
assert sys.argv[1:] == ['install', '--json']
print('private', file=sys.stderr, flush=True)
print(json.dumps({'command': 'install', 'step': 'pull', 'log': 'private'}), file=sys.stderr, flush=True)
Path('ready').touch()
for attempt in range(500):
    if Path('finish').exists(): break
    time.sleep(0.01)
print(json.dumps({'command': 'install', 'ok': False, 'error': 'pull', 'log': 'private'}))
sys.exit(1)
''')
        (self.root / '.env').touch()
        lease = self.root / '.harbor/control.lock'
        with lease.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            jobs = control.Jobs(self.root, ['install'], lock.fileno())
            key = 'c' * 32
            self.assertEqual(jobs.submit(key, 'install')[0], 202)
            deadline = time.monotonic() + 3
            while not (self.root / 'ready').exists() and time.monotonic() < deadline:
                time.sleep(0.01)
        try:
            self.assertTrue((self.root / 'ready').exists())
            with lease.open('a') as other, self.assertRaises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            (self.root / 'finish').touch()
            jobs.close()
        with lease.open('a') as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        job = jobs.get(key)
        self.assertEqual(job['state'], 'failed')
        self.assertEqual(job['result']['error'], 'pull')
        self.assertEqual(job['events'][2]['step'], 'pull')
        self.assertNotIn('private', json.dumps(job))
        self.assertEqual(jobs.submit('d' * 32, 'static')[0], 503)

    def test_no_sensitive_fields(self):
        safe = control.summary({'url': 'private', 'hint': 'private', 'log': 'private', 'checks': {'bad': 'private'},
                                'services': {'webtop': 'running', 'proxy': 'private'},
                                'claude': {'version': 'private', 'log': 'private', 'running': True}})
        self.assertNotIn('private', json.dumps(safe))
        self.assertEqual(safe['services'], {'webtop': 'running'})
        self.assertTrue(safe['claude']['running'])

    def test_no_root_or_shared_state(self):
        with patch.object(os, 'geteuid', return_value=0), self.assertRaises(PermissionError):
            control.serve(self.root, [])
        (self.root / '.harbor').chmod(0o755)
        with self.assertRaises(PermissionError):
            control.private_folder(self.root / '.harbor')


@unittest.skipIf(os.geteuid() == 0, 'Control service refuses root')
class HostOnlyAPI(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name, data, mode in public_files(ROOT):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(mode)
        self.address = self.root / '.harbor/control.sock'
        self.process = subprocess.Popen([str(self.root / 'harbor'), 'control', '--json'], cwd=self.root,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop)
        deadline = time.monotonic() + 5
        while not self.address.is_socket():
            if self.process.poll() is not None or time.monotonic() > deadline:
                self.fail('Control service did not start')
            time.sleep(0.02)

    def stop(self):
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
        try:
            output, errors = self.process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.communicate()
            raise
        self.assertEqual(self.process.returncode, 0, errors)
        self.assertTrue(json.loads(output)['ok'])
        self.assertFalse(self.address.exists())

    def request(self, path, body=None, **headers):
        client = http.client.HTTPConnection('localhost')
        client.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.sock.settimeout(5)
        try:
            client.sock.connect(str(self.address))
            if body is not None:
                headers['Content-Type'] = 'application/json'
            client.request('GET' if body is None else 'POST', path, None if body is None else json.dumps(body), headers)
            response = client.getresponse()
            data = response.read()
            return response.status, data.decode() if response.getheader('Content-Type') == 'text/event-stream' else json.loads(data)
        finally:
            client.close()

    def test_static_job_sse_and_deduplication(self):
        self.assertEqual(self.address.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.address.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.request('/v1/capabilities')[1]['operations'], sorted(control.READS))
        key = 'a' * 32
        path = '/v1/jobs/' + key
        submission = {'id': key, 'operation': 'static'}
        self.assertEqual(self.request('/v1/jobs', submission)[0], 202)
        code, stream = self.request(path + '/events')
        self.assertEqual(code, 200)
        states = [json.loads(line[6:])['state'] for line in stream.splitlines() if line.startswith('data: ')]
        self.assertEqual(states, ['accepted', 'running', 'succeeded'])
        result = self.request(path)[1]
        self.assertTrue(result['result']['checks']['integrity'])
        self.assertEqual(self.request('/v1/jobs', submission), (200, result))
        self.assertEqual(self.request('/v1/jobs', dict(submission, operation='status'))[0], 409)
        tail = self.request(path + '/events', **{'Last-Event-ID': '2'})[1]
        self.assertIn('succeeded', tail)
        self.assertNotIn('accepted', tail)
        self.assertEqual(self.request(path + '/events', **{'Last-Event-ID': '999'})[0], 400)
        self.assertEqual((self.address.parent / 'jobs' / (key + '.json')).stat().st_mode & 0o777, 0o600)

    def test_rejects_unapproved_operations_and_extra_input(self):
        job = {'id': 'b' * 32, 'operation': 'static'}
        for operation in [*control.OPT_IN, 'uninstall', 'restore', 'shell', 'open', 'init']:
            self.assertEqual(self.request('/v1/jobs', dict(job, operation=operation))[0], 403)
        self.assertEqual(self.request('/v1/jobs', dict(job, args=['--runtime']))[0], 400)
        self.assertEqual(self.request('/v1/jobs', dict(job, id='../bad'))[0], 400)
        self.assertEqual(self.request('/v1/jobs', job, Origin='https://example.invalid')[0], 400)
        self.assertEqual(self.request('/v1/jobs/' + job['id'])[0], 404)
