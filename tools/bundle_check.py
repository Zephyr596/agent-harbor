"""Read-only, network-free validation of an installation bundle on the preparation host."""
import argparse
import json
from pathlib import Path
import re
import shutil
import stat

import native_apps
import offline
from prepare import read_env

ROOT = Path(__file__).resolve().parents[1]
RESUME_MIN = 8 * 1024**2


class InvalidBundle(ValueError):
    def __init__(self, component):
        self.component = component
        super().__init__('Cannot verify offline component: ' + component)


def applications(architecture, profile):
    if profile == 'base':
        return
    if architecture == 'amd64':
        spec = json.loads((ROOT / 'apps.lock.json').read_bytes())['chrome']
        yield 'chrome', spec['layer_digest'].removeprefix('sha256:'), spec['layer_size']
        return
    for component in ('chrome', 'claude') if profile == 'desktop' else ('chrome',):
        spec, _ = native_apps.package(component)
        yield component, spec['sha256'], spec['size']
    if profile == 'desktop':
        for spec, _ in native_apps.keyring_packages():
            yield 'keyring', spec['sha256'], spec['size']


def reparse_point(info):
    return bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def download_plan(folder, architecture, profile, *, allow_missing=False):
    if (folder.is_symlink()
            or folder.resolve().is_relative_to(ROOT) or profile not in ('base', 'chrome', 'desktop')
            or (profile == 'desktop' and architecture != 'arm64')):
        raise InvalidBundle('directory')
    disk = folder
    if allow_missing:
        while not disk.exists() and not disk.is_symlink() and disk != disk.parent:
            disk = disk.parent
        if (folder.absolute() != folder.resolve()
                or any(reparse_point(path.lstat()) for path in (disk, *disk.parents))):
            raise InvalidBundle('directory')
    if not disk.is_dir() or reparse_point(disk.lstat()):
        raise InvalidBundle('directory')
    images, manifests, packages = offline.pins(architecture)
    other = offline.pins('arm64' if architecture == 'amd64' else 'amd64')[2]
    for path in folder.iterdir() if disk == folder else ():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or reparse_point(info) or info.st_nlink != 1:
            raise InvalidBundle('directory')
        if path.name in packages:
            if offline.digest(path) == other.get(path.name):
                raise InvalidBundle('architecture')
        elif path.name != '.DS_Store' and not re.fullmatch(r'[a-f0-9]{64}(?:\.partial)?', path.name):
            raise InvalidBundle('directory')
    sizes = json.loads(Path(__file__).with_name('offline-sizes.json').read_bytes())[architecture]
    values = read_env(ROOT / '.env.example')
    required = set(packages)
    for service, (key, image) in images.items():
        required.update(item.split('@')[-1].removeprefix('sha256:') for item in (values[key], manifests[service], image))
    if not required.issubset(sizes):
        raise InvalidBundle('base')
    components = dict.fromkeys(sizes, 'base')
    for component, name, size in applications(architecture, profile):
        sizes[name] = size
        components[name] = component
    missing = {}
    remaining = 0
    partial_bytes = 0
    recovered = 0
    for name, size in sizes.items():
        expected = packages.get(name, name)
        if not re.fullmatch('[a-f0-9]{64}', expected) or type(size) is not int or size <= 0:
            raise InvalidBundle(components[name])
        target = folder / name
        if target.is_file() and target.stat().st_size == size and offline.digest(target) == expected:
            continue
        partial = folder / (expected + '.partial')
        if size >= RESUME_MIN and partial.is_file():
            length = partial.stat().st_size
            if length == size and offline.digest(partial) == expected:
                recovered += 1
                continue
            if length < size:
                partial_bytes += length
        component = components[name]
        missing[component] = missing.get(component, 0) + 1
        remaining += size
    needed = remaining - partial_bytes
    return dict(files=len(sizes), bytes=sum(sizes.values()), missing=missing, recoverable=recovered,
                estimated_bytes=needed, partial_bytes=partial_bytes,
                space_ok=not needed or shutil.disk_usage(disk).free >= needed + 64 * 1024**2)


def download_summary(plan):
    labels = {'base': 'base components', 'chrome': 'Chrome', 'claude': 'Claude', 'keyring': 'keyring'}
    items = ', '.join(f'{labels[key]}: {count}' for key, count in plan['missing'].items())
    amount = (plan['estimated_bytes'] + 1024**2 - 1) // 1024**2
    lines = ['Missing: ' + (items or 'none'), f'Estimated download: {amount} MiB.']
    if plan['partial_bytes']:
        lines.append('Parts that can be resumed are subtracted; the server may require a full download.')
    if plan['recoverable']:
        lines.append(f'{plan["recoverable"]} more files can be recovered locally.')
    if not plan['space_ok']:
        lines.append('Not enough space. Leave an extra 64 MiB for the download or choose another folder.')
    return '\n'.join(lines)


def verified_files(folder, architecture, profile):
    component = 'directory'
    try:
        if (folder.is_symlink() or not folder.is_dir() or folder.resolve().is_relative_to(ROOT)
                or profile not in ('base', 'chrome', 'desktop') or (profile == 'desktop' and architecture != 'arm64')):
            raise ValueError()
        component = 'base'
        images, _, packages = offline.pins(architecture)
        values = read_env(ROOT / '.env.example')
        _, files = offline.validate(folder, values, architecture)
        for key, _ in images.values():
            name = values[key].split('@sha256:')[1]
            files[name] = folder / name
        for name in packages:
            files[name] = folder / name
        for component, name, size in applications(architecture, profile):
            if not re.fullmatch('[a-f0-9]{64}', name):
                raise ValueError()
            files[name] = offline.verified(folder, name, name)
            if files[name].stat().st_size != size:
                raise ValueError()
        return files
    except (ValueError, OSError, KeyError, IndexError, TypeError) as error:
        raise InvalidBundle(component) from error


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--arch', choices=('amd64', 'arm64'), required=True)
    parser.add_argument('--profile', choices=('base', 'chrome', 'desktop'))
    parser.add_argument('--plan', action='store_true', help='Estimate missing downloads without changing files')
    args = parser.parse_args()
    profile = args.profile or ('desktop' if args.arch == 'arm64' else 'chrome')
    if args.arch == 'amd64' and profile == 'desktop':
        parser.error('Desktop profile requires --arch arm64')
    report = dict(schema=1, arch=args.arch, profile=profile, ok=False)
    try:
        if args.plan:
            plan = download_plan(args.folder, args.arch, profile)
            report.update(mode='plan', ok=plan['space_ok'], **plan)
            if not plan['space_ok']:
                report['error'] = 'space'
        else:
            files = verified_files(args.folder, args.arch, profile)
            report.update(ok=True, files=len(files), bytes=sum(path.stat().st_size for path in files.values()))
    except InvalidBundle as error:
        report['error'] = error.component
    except OSError:
        report['error'] = 'directory'
    except (ValueError, KeyError, TypeError):
        report['error'] = 'base'
    print(json.dumps(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
