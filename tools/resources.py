"""Read-only resource samples for one managed workspace."""
import math
from pathlib import Path
import re
import statistics
import time


def memory_bytes(text):
    match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(B|[KMGT]iB)', text.strip())
    if not match:
        raise ValueError('Unknown memory unit')
    return round(float(match[1]) * 1024 ** ('B', 'KiB', 'MiB', 'GiB', 'TiB').index(match[2]))


def host_used():
    values = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        name, _, value = line.partition(':')
        if name in ('MemTotal', 'MemAvailable'):
            values[name] = int(value.split()[0]) * 1024
    return values['MemTotal'] - values['MemAvailable']


def native_ids(docker, root):
    result = docker('ps', '-a', '--no-trunc', '--format', '{{.Names}}\t{{.ID}}\t{{.State}}\t'
                    '{{.Label "agent-harbor.workspace"}}\t{{.Label "agent-harbor.app"}}')
    if result.returncode:
        raise ValueError('Cannot inspect native sessions')
    sessions = {}
    for line in result.stdout.splitlines():
        name, identifier, state, folder, app = line.split('\t')
        if name not in ('harbor-native-chrome', 'harbor-native-claude'):
            continue
        if (folder != str(root) or name != 'harbor-native-' + app or state != 'running'
                or not re.fullmatch('[a-f0-9]{64}', identifier) or name in sessions):
            raise ValueError('Unverified native session')
        sessions[name] = identifier
    return sessions


def parse(text, containers):
    rows = {}
    for line in text.splitlines():
        name, cpu, memory = line.split('\t')
        if name not in containers or containers[name] in rows:
            raise ValueError('Unexpected service')
        service = containers[name]
        percent = float(cpu.removesuffix('%'))
        if not cpu.endswith('%') or not math.isfinite(percent) or percent < 0:
            raise ValueError('Invalid CPU')
        rows[service] = {'cpu_percent': percent, 'memory_bytes': memory_bytes(memory.partition('/')[0])}
    if set(rows) != set(containers.values()):
        raise ValueError('Incomplete sample')
    rows['workspace'] = {key: round(sum(row[key] for row in rows.values()), 2)
                         for key in ('cpu_percent', 'memory_bytes')}
    return rows


def sample(docker, inventory, services, count, native_root=None):
    started = time.monotonic()
    expected = dict.fromkeys(services, 'running')
    samples = []
    if inventory() != expected:
        raise ValueError('Workspace not running')
    sessions = native_ids(docker, native_root) if native_root else {}
    containers = {'sandbox-' + service: service for service in services}
    containers.update({name: name.removeprefix('harbor-native-') for name in sessions})
    for index in range(count):
        if index:
            time.sleep(1)
        result = docker('stats', '--no-stream', '--format', '{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}',
                        *[sessions.get(name, name) for name in containers])
        if result.returncode:
            raise ValueError('Stats unavailable')
        rows = parse(result.stdout, containers)
        if inventory() != expected or (native_root and native_ids(docker, native_root) != sessions):
            raise ValueError('Workspace changed')
        rows['host'] = {'memory_bytes': host_used()}
        samples.append(rows)
    summary = {}
    for name, metrics in samples[0].items():
        summary[name] = {}
        for metric in metrics:
            values = [item[name][metric] for item in samples]
            summary[name][metric] = {'median': round(statistics.median(values), 2), 'peak': max(values)}
    return {'samples': count, 'elapsed_seconds': round(time.monotonic() - started, 2), 'summary': summary}
