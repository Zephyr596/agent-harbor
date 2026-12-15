"""Read process isolation evidence inside a single native app container."""
import json
from pathlib import Path
import sys


def status(process):
    return dict(line.split(':', 1) for line in (process / 'status').read_text().splitlines() if ':' in line)


def inspect(proc):
    parent = status(proc / '1')
    base_filters = int(parent['Seccomp_filters'])
    depth = len(parent['NSpid'].split())
    checks = {
        'container_seccomp': int(parent['Seccomp']) == 2 and base_filters > 0,
        'non_root': all(int(value) != 0 for value in parent['Uid'].split()),
        'no_new_privileges': int(parent['NoNewPrivs']) == 1,
        'capabilities_dropped': int(parent['CapEff'], 16) == 0 and int(parent['CapBnd'], 16) == 0,
    }
    renderers = []
    for process in proc.glob('[0-9]*'):
        try:
            args = (process / 'cmdline').read_bytes().replace(b'\0', b' ').split()
            if len(args) < 2 or args[1] != b'--type=renderer':
                continue
            fields = status(process)
            renderers.append({
                'nested_pid': len(fields['NSpid'].split()) > depth,
                'additional_filter': int(fields['Seccomp']) == 2 and int(fields['Seccomp_filters']) > base_filters,
                'restricted': int(fields['NoNewPrivs']) == 1 and int(fields['CapEff'], 16) == 0,
                'sandbox_flags': not any(arg.split(b'=', 1)[0] in (b'--no-sandbox', b'--disable-seccomp-filter-sandbox',
                                                                    b'--disable-namespace-sandbox') for arg in args),
            })
        except (FileNotFoundError, ProcessLookupError):
            continue
    checks['renderers_present'] = bool(renderers)
    for key in ('nested_pid', 'additional_filter', 'restricted', 'sandbox_flags'):
        checks[key] = bool(renderers) and all(item[key] for item in renderers)
    return {'passed': all(checks.values()), 'renderer_count': len(renderers), 'checks': checks}


if __name__ == '__main__':
    try:
        result = inspect(Path('/proc'))
    except (OSError, KeyError, ValueError):
        result = {'passed': False, 'error': 'process_evidence_unavailable'}
    print(json.dumps(result))
    sys.exit(0 if result['passed'] else 1)
