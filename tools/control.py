"""Host-only job API over a private Unix socket. No TCP listener or shell input."""
import fcntl
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time


READS = {
    'static': ('doctor', '--static'),
    'preflight': ('doctor',),
    'local': ('doctor', '--local'),
    'status': ('status',),
    'apps': ('app', 'status'),
}
OPT_IN = {
    'install': ('install',),
    'start': ('start',),
    'stop': ('stop',),
    'runtime': ('doctor', '--runtime'),
    'install-chrome': ('app', 'install-chrome'),
    'install-claude': ('app', 'install-claude'),
    'setup-keyring': ('app', 'setup-keyring'),
    'update-claude': ('update', 'claude'),
}
STEPS = {'prepare', 'config', 'pull', 'build', 'up', 'start', 'stop', *OPT_IN}
JOB_ID = re.compile(r'[0-9a-f]{32}')
TERMINAL = {'succeeded', 'failed', 'interrupted'}


def private_folder(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
        raise PermissionError('Private operator directory required')


def summary(report):
    safe = {'checks': {name: value for name, value in report.get('checks', {}).items()
                       if re.fullmatch(r'[a-z0-9_-]{1,64}', name) and isinstance(value, bool)}}
    if 'services' in report:
        safe['services'] = {name: state for name, state in report['services'].items()
                            if name in ('webtop', 'firewall', 'singbox') and state in
                            ('absent', 'running', 'created', 'restarting', 'paused', 'exited', 'removing', 'dead')}
    for key in ('desktop_ready', 'busy', 'keyring', 'rollback_pending'):
        if isinstance(report.get(key), bool):
            safe[key] = report[key]
    for name in ('chrome', 'claude'):
        if name in report:
            safe[name] = {key: report[name].get(key) is True for key in ('present', 'installed', 'running', 'recovery')}
            version = report[name].get('version')
            if isinstance(version, str) and re.fullmatch(r'[0-9][a-zA-Z0-9.+:~-]{0,63}', version):
                safe[name]['version'] = version
    error = report.get('error')
    if isinstance(error, str) and re.fullmatch(r'[a-z_]{1,48}', error):
        safe['error'] = error
    return safe


class Jobs:
    def __init__(self, root, allowed, lock_fd=None):
        self.root = root
        self.folder = root / '.harbor/jobs'
        private_folder(self.folder)
        self.operations = {**READS, **{key: OPT_IN[key] for key in allowed}}
        self.changed = threading.Condition()
        self.active = None
        self.worker = None
        self.lock_fd = lock_fd
        self.closing = False
        for path in self.folder.glob('*.json'):
            if JOB_ID.fullmatch(path.stem):
                job = self.get(path.stem)
                if job['state'] not in TERMINAL:
                    self.record(job, 'interrupted', error='control_restarted')

    def get(self, identifier):
        if not JOB_ID.fullmatch(identifier):
            return None
        path = self.folder / (identifier + '.json')
        if path.is_symlink():
            raise PermissionError('Invalid job file')
        if not path.is_file():
            return None
        job = json.loads(path.read_text())
        if job['id'] != identifier:
            raise ValueError('Invalid job identifier')
        return job

    def record(self, job, state, **details):
        with self.changed:
            job.update(state=state, **details)
            job['events'].append({'state': state, 'time': int(time.time()), **details})
            with tempfile.NamedTemporaryFile(mode='w', dir=self.folder, delete=False) as output:
                json.dump(job, output)
            os.replace(output.name, self.folder / (job['id'] + '.json'))
            self.changed.notify_all()

    def submit(self, identifier, operation):
        with self.changed:
            if self.closing:
                return 503, {'error': 'closing'}
            if not isinstance(identifier, str) or not JOB_ID.fullmatch(identifier) or not isinstance(operation, str):
                return 400, {'error': 'invalid_job'}
            if operation not in self.operations:
                return 403, {'error': 'not_enabled'}
            previous = self.get(identifier)
            if previous:
                if previous['operation'] != operation:
                    return 409, {'error': 'id_conflict'}
                return 200, previous
            if self.active:
                return 409, {'error': 'busy', 'active': self.active}
            if operation == 'install' and not (self.root / '.env').is_file():
                return 409, {'error': 'init_required'}
            job = {'id': identifier, 'operation': operation, 'events': []}
            self.record(job, 'accepted')
            self.active = identifier
            self.worker = threading.Thread(target=self.execute, args=(job,), daemon=False)
            try:
                self.worker.start()
            except RuntimeError:
                self.active = None
                self.worker = None
                self.record(job, 'failed', error='worker_unavailable')
                return 503, {'error': 'worker_unavailable'}
            return 202, {'id': identifier, 'state': 'accepted'}

    def close(self):
        with self.changed:
            self.closing = True
            worker = self.worker
        if worker:
            worker.join()

    def execute(self, job):
        try:
            self.record(job, 'running')
            arguments = self.operations[job['operation']]
            command = [sys.executable, str(self.root / 'harbor'), *arguments, '--json']
            with tempfile.TemporaryFile() as output, subprocess.Popen(
                command, cwd=self.root, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.PIPE,
                pass_fds=() if self.lock_fd is None else (self.lock_fd,),
                env={'PATH': os.environ['PATH'], 'HOME': str(Path.home()), 'PYTHONDONTWRITEBYTECODE': '1'},
            ) as process:
                for line in process.stderr:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get('command') == arguments[0] and event.get('step') in STEPS:
                        self.record(job, 'running', step=event['step'])
                code = process.wait()
                output.seek(0)
                report = json.load(output)
            if report.get('command') != arguments[0]:
                raise ValueError('Unexpected command result')
            state = 'succeeded' if code == 0 and report.get('ok') is True else 'failed'
            result = summary(report)
            if result.get('error') in ('command_unavailable', 'input_or_io'):
                state = 'interrupted'
            with self.changed:
                self.record(job, state, result=result)
                self.active = None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            with self.changed:
                self.record(job, 'interrupted', error='result_unavailable')
                self.active = None


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass

    def reply(self, code, value):
        body = json.dumps(value).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != '/v1/jobs':
            return self.reply(404, {'error': 'not_found'})
        if ('Origin' in self.headers or 'Transfer-Encoding' in self.headers or
                self.headers.get('Content-Type') != 'application/json' or len(self.headers.get_all('Content-Length', [])) != 1):
            return self.reply(400, {'error': 'invalid_headers'})
        try:
            size = int(self.headers['Content-Length'])
            if not 0 < size <= 512:
                raise ValueError
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict) or set(request) != {'id', 'operation'}:
                raise ValueError
        except ValueError:
            return self.reply(400, {'error': 'invalid_job'})
        self.reply(*self.server.jobs.submit(request['id'], request['operation']))

    def do_GET(self):
        jobs = self.server.jobs
        if self.path == '/v1/capabilities':
            return self.reply(200, {'operations': sorted(jobs.operations), 'active': jobs.active})
        match = re.fullmatch(r'/v1/jobs/([0-9a-f]{32})(/events)?', self.path)
        if not match or not (job := jobs.get(match[1])):
            return self.reply(404, {'error': 'not_found'})
        if not match[2]:
            return self.reply(200, job)
        cursor = self.headers.get('Last-Event-ID', '0')
        if not re.fullmatch('[0-9]{1,6}', cursor) or int(cursor) > len(job['events']):
            return self.reply(400, {'error': 'invalid_cursor'})
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        index = int(cursor)
        try:
            while True:
                with jobs.changed:
                    job = jobs.get(match[1])
                    if index == len(job['events']) and job['state'] not in TERMINAL:
                        jobs.changed.wait(timeout=5)
                        job = jobs.get(match[1])
                for event in job['events'][index:]:
                    index += 1
                    self.wfile.write(f'id: {index}\ndata: {json.dumps(event)}\n\n'.encode())
                if job['state'] in TERMINAL:
                    return
                self.wfile.write(b': heartbeat\n\n')
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def serve(root, allowed):
    if os.geteuid() == 0:
        raise PermissionError('Use an ordinary operator account')
    folder = root / '.harbor'
    private_folder(folder)
    address = folder / 'control.sock'
    with os.fdopen(os.open(folder / 'control.lock', os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if address.is_socket() and not address.is_symlink():
            address.unlink()
        with Server(str(address), Handler) as server:
            try:
                address.chmod(0o600)
                server.jobs = Jobs(root, allowed, lock.fileno())
                server.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                pass
            finally:
                address.unlink(missing_ok=True)
                if getattr(server, 'jobs', None):
                    server.jobs.close()
