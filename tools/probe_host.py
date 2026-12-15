"""Describe local prerequisites without contacting engines or starting a VM."""
import argparse
import importlib.util
import json
import os
import platform
import shutil
import sys
from pathlib import Path


def is_wsl():
    return platform.system() == 'Linux' and ('microsoft' in platform.release().lower()
                                            or 'WSL_INTEROP' in os.environ or 'WSL_DISTRO_NAME' in os.environ)


def wsl_executable():
    if platform.system() != 'Windows':
        return None
    root = Path(os.environ.get('SystemRoot', ''))
    executable = root / 'System32/wsl.exe'
    return executable if root.is_absolute() and executable.is_file() else None


def mac_experiment():
    path = '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'
    tools = {name: bool(shutil.which(name, path=path)) for name in ('python3', 'colima', 'docker', 'ssh', 'osascript')}
    blockers = [name + '_missing' for name, present in tools.items() if not present]
    if not os.getuid():
        blockers.append('regular_user_required')
    if shutil.disk_usage(Path.home()).free < 16 * 1024**3:
        blockers.append('creation_disk_below_16_gib')
    return {'tools': tools, 'blockers': blockers, 'versions_checked': False, 'requires_opt_in': True,
            'guide': 'docs/NATIVE-ARM64.md', 'next': 'stop' if blockers else 'mac/Harbor.command diagnose'}


def probe():
    system = platform.system()
    machine = platform.machine().lower()
    arch = {'x86_64': 'amd64', 'arm64': 'arm64', 'aarch64': 'arm64'}.get(machine, machine)
    wsl = is_wsl()
    release = {}
    if system == 'Linux':
        try:
            release = platform.freedesktop_os_release()
        except OSError:
            pass
    target = (not wsl and system == 'Linux' and machine == 'x86_64'
              and release.get('ID') == 'ubuntu' and release.get('VERSION_ID') == '24.04')
    tools = {name: bool(shutil.which(name)) for name in ('docker', 'curl')}
    if system == 'Windows':
        tools['wsl'] = bool(wsl_executable())
    free = shutil.disk_usage(Path(__file__).resolve().parent).free
    blockers = []
    if not target:
        blockers.append('runtime_unverified')
    if arch != 'amd64':
        blockers.append('amd64_applications_require_validation')
    for name in ('docker', 'curl'):
        if not tools[name]:
            blockers.append(name + '_cli_missing')
    if free < 10 * 1024**3:
        blockers.append('project_disk_below_10_gib')
    report = {'schema': 1, 'system': system, 'arch': arch, 'wsl': wsl, 'tools': tools,
              'project_free_bytes': free, 'platform_matches_installer': target,
              'engine_checked': False, 'blockers': blockers,
              'next': 'stop' if blockers else 'harbor doctor --json'}
    if system == 'Darwin' and machine == 'arm64':
        report['experimental_mac'] = mac_experiment()
    if system == 'Windows':
        report['experimental_windows'] = {'guide': 'docs/WINDOWS.md', 'deployment': False,
                                          'next': 'py -3 tools/windows_workspace.py status',
                                          'guest_probe_available': arch == 'amd64' and tools['wsl']}
    return report


def local_plan(folder=None):
    report = dict(schema=1, route='unsupported', source_verified=False, engine_checked=False,
                  deployment=False, blockers=[], next='stop', ok=False)
    if sys.version_info < (3, 10):
        return report | {'blockers': ['python_310_required']}
    try:
        from package_release import ROOT, public_files
        names = {name for name, data, mode in public_files(ROOT)}
        required = {'tools/probe_host.py', 'tools/package_release.py', 'tools/bundle_check.py',
                    'tools/offline.py', 'tools/native_apps.py', 'tools/prepare.py', 'tools/offline-sizes.json',
                    '.env.example', 'apps.lock.json', 'apps-arm64.lock.json', 'keyring-arm64.lock.json',
                    'mac/Harbor.command', 'tools/mac_workspace.py', 'Harbor.cmd', 'tools/windows_launcher.py'}
        if not required <= names:
            raise ValueError('Incomplete source')
    except (ImportError, OSError, ValueError, RuntimeError):
        return report | {'blockers': ['source_unconfirmed']}
    report['source_verified'] = True
    system = platform.system()
    machine = platform.machine().lower()
    blockers = report['blockers']
    if system == 'Darwin' and machine == 'arm64':
        route, arch, profile = 'mac', 'arm64', 'desktop'
        guide, diagnostic = 'docs/NATIVE-ARM64.md', 'mac/Harbor.command diagnose'
        try:
            blockers.extend(mac_experiment()['blockers'])
        except (OSError, RuntimeError):
            blockers.append('host_unconfirmed')
        if not os.access(ROOT / 'mac/Harbor.command', os.X_OK):
            blockers.append('launcher_not_executable')
    elif system == 'Windows' and machine in ('amd64', 'x86_64'):
        route, arch, profile = 'windows', 'amd64', 'chrome'
        guide, diagnostic = 'docs/WINDOWS.md', 'Harbor.cmd --check'
        if sys.maxsize <= 2**32:
            blockers.append('python_x64_required')
        if not all(importlib.util.find_spec(module) for module in ('tkinter', '_tkinter')):
            blockers.append('tk_missing')
        if not wsl_executable():
            blockers.append('wsl_missing')
    else:
        return report | {'blockers': ['unsupported_local_platform']}
    bundle = dict(arch=arch, profile=profile, verified=False)
    report.update(route=route, guide=guide, bundle=bundle, versions_checked=False)
    import bundle_check
    try:
        home = Path.home().resolve()
        if folder is None:
            base = home / ('Library/Application Support' if route == 'mac' else 'AppData/Local')
            folder = base / 'AgentHarbor' / 'bundles' / arch
            bundle['suggested_folder'] = str(folder)
        folder = folder.absolute()
        if route == 'windows':
            if str(folder).startswith('\\\\'):
                return report | {'blockers': [*blockers, 'local_directory_required']}
            if os.name == 'nt':
                import ctypes
                if ctypes.windll.kernel32.GetDriveTypeW(folder.anchor) != 3:
                    return report | {'blockers': [*blockers, 'local_directory_required']}
        plan = bundle_check.download_plan(folder, arch, profile, allow_missing=True)
        bundle.update(plan)
        if not plan['space_ok']:
            blockers.append('bundle_space')
        elif route == 'mac' and plan['estimated_bytes'] and 'creation_disk_below_16_gib' not in blockers:
            disk = next(path for path in (folder, *folder.parents) if path.exists())
            if (disk.stat().st_dev == home.stat().st_dev
                    and shutil.disk_usage(home).free < 16 * 1024**3 + plan['estimated_bytes']):
                blockers.append('creation_disk_after_download')
        if not (plan['missing'] or plan['recoverable']):
            bundle_check.verified_files(folder, arch, profile)
            bundle['verified'] = True
    except bundle_check.InvalidBundle as error:
        blockers.append('bundle_' + error.component)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError):
        blockers.append('bundle_unconfirmed')
    if not blockers:
        report.update(ok=True, next=diagnostic if bundle['verified'] else 'download_bundle')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--local', action='store_true', help='Check first-use Mac or Windows prerequisites only')
    parser.add_argument('--folder', type=Path, help='Dedicated local offline bundle directory')
    args = parser.parse_args()
    if args.folder is not None and not args.local:
        parser.error('--folder requires --local')
    if not args.local:
        print(json.dumps(probe()))
        return 0
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    report = local_plan(args.folder)
    print(json.dumps(report))
    return int(not report['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
