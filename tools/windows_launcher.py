"""Verify the extracted public source before opening the Windows dashboard."""
from pathlib import Path
import platform
import runpy
import sys

TOOLS = Path(__file__).resolve().parent
REQUIRED = {'Harbor.cmd', 'tools/windows_launcher.py', 'tools/windows_dashboard.pyw', 'tools/windows_workspace.py',
            'tools/wsl_guest_probe.py', 'tools/wsl_desktop.py', 'tools/wsl_image.py', 'tools/wsl_prepare.py', 'tools/desktop_viewer.py', 'tools/package_release.py',
            'tools/probe_host.py', 'tools/bundle_check.py', 'tools/native_apps.py', 'tools/offline.py', 'tools/prepare.py'}


def main():
    if sys.argv[1:] not in ([], ['--check']):
        return 2
    if sys.version_info < (3, 10):
        print('Python 3.10 or newer is required.', file=sys.stderr)
        return 1
    sys.path.append(str(TOOLS))
    try:
        from package_release import public_files
        names = {name for name, data, mode in public_files(TOOLS.parent)}
        if not REQUIRED <= names:
            raise ValueError('Missing launcher files')
    except (ImportError, OSError, ValueError):
        print('Source check failed. Extract a verified ZIP into a new folder. Do not regenerate checksums.', file=sys.stderr)
        return 1
    if sys.platform != 'win32' or platform.machine().lower() not in ('amd64', 'x86_64') or sys.maxsize <= 2**32:
        print('Windows x64 and 64-bit Python are required.', file=sys.stderr)
        return 1
    try:
        import tkinter
    except ImportError:
        print('Python Tk support is missing.', file=sys.stderr)
        return 1
    try:
        dashboard = runpy.run_path(str(TOOLS / 'windows_dashboard.pyw'))
        if sys.argv[1:]:
            if dashboard['run'](smoke=True) != 21:
                return 1
            print('Windows launcher: source and dashboard OK. WSL and Docker not checked.')
        else:
            dashboard['run']()
    except (ImportError, OSError, tkinter.TclError):
        print('Could not open the dashboard. Check Python Tk and the source ZIP.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
