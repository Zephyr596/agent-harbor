"""Fetch public, digest-pinned image blobs without a local Docker daemon."""
import argparse
import concurrent.futures
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import threading
import time

from prepare import read_env
from bundle_check import download_plan, reparse_point, RESUME_MIN
import native_apps
from offline import digest, manifest, pins, validate

ROOT = Path(__file__).resolve().parents[1]


class ResumeRefused(ValueError):
    pass


def lock_partial(descriptor, size):
    if os.name == 'nt':
        import msvcrt
        os.lseek(descriptor, size, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        os.lseek(descriptor, 0, os.SEEK_SET)
    else:
        import fcntl
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def handle_digest(handle):
    # Hash through the locking handle: on Windows another handle cannot read across the locked byte.
    handle.seek(0)
    result = hashlib.sha256()
    for block in iter(lambda: handle.read(1024 * 1024), b''):
        result.update(block)
    handle.seek(0)
    return result.hexdigest()


def finish_partial(path, handle, target=None):
    if handle is not None:
        info = os.fstat(handle.fileno())
        if os.name == 'nt':
            handle.close()
        current = path.lstat()
        if reparse_point(current) or current.st_nlink != 1 or not os.path.samestat(info, current):
            raise ValueError('Partial download changed')
    if target is None:
        path.unlink()
    else:
        os.replace(path, target)


@contextlib.contextmanager
def partial_file(target, expected, size):
    if os.name not in ('posix', 'nt') or size is None or size < RESUME_MIN:
        with tempfile.TemporaryDirectory(dir=target.parent) as directory:
            yield Path(directory) / 'download', [], None
        return
    partial = target.parent / (expected + '.partial')
    if os.name == 'nt':
        flags = os.O_RDWR | os.O_BINARY
        try:
            current = partial.lstat()
        except FileNotFoundError:
            flags |= os.O_CREAT | os.O_EXCL
        else:
            if reparse_point(current) or not stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
                raise ValueError('Unsafe partial download')
    else:
        flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(partial, flags, 0o600)
    with os.fdopen(descriptor, 'r+b') as output:
        lock_partial(descriptor, size)
        info = os.fstat(descriptor)
        current = partial.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or reparse_point(current)
                or not os.path.samestat(info, current)
                or (os.name == 'posix' and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
            raise ValueError('Unsafe partial download')
        if info.st_size >= size:
            if info.st_size == size and handle_digest(output) == expected:
                finish_partial(partial, output, target)
                yield None, [], None
                return
            output.truncate(0)
        yield partial, ['--continue-at', '-', '--max-filesize', str(size)], output


def registry_token(repository):
    lock = threading.Lock()
    token = None

    def acquire():
        nonlocal token
        with lock:
            if token is None:
                url = f'https://ghcr.io/token?service=ghcr.io&scope=repository:{repository}:pull'
                response = subprocess.check_output(['curl', '-q', '-fsS', '--retry', '2', '--retry-max-time', '30',
                                                    '--max-time', '15', url])
                value = json.loads(response)['token']
                if not isinstance(value, str) or not value or '\n' in value or '\r' in value:
                    raise ValueError('Invalid registry token')
                token = value
            return token

    return acquire


def download(url, target, expected, get_token=None, size=None):
    if not re.fullmatch('[a-f0-9]{64}', expected):
        raise ValueError('Invalid download digest')
    if not target.is_symlink() and target.is_file() and digest(target) == expected:
        return
    with partial_file(target, expected, size) as (output, resume, handle):
        if output is None:
            return
        header = f'Authorization: Bearer {get_token()}\n' if get_token else ''
        if '/manifests/' in url:
            header += 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json\n'
        result = subprocess.run(['curl', '-q', '-fsSL', '--proto', '=https', '--connect-timeout', '20',
                                 '--max-time', '1800', '--write-out', '%{http_code}', '-H', '@-',
                                 *resume, '-o', str(output), url],
                                input=header, text=True, stdout=subprocess.PIPE)
        if resume and result.returncode in (33, 36):
            finish_partial(output, handle)
            raise ResumeRefused('Server refused resume; partial discarded. Run again for a fresh download.')
        result.check_returncode()
        actual = handle_digest(handle) if handle is not None else digest(output)
        if (size is not None and output.stat().st_size != size) or actual != expected:
            if resume:
                finish_partial(output, handle)
            raise ValueError(f'Checksum mismatch: {target.name}')
        finish_partial(output, handle, target)
        print(target.name, target.stat().st_size, flush=True)


def download_retry(url, target, expected, get_token=None, size=None):
    for attempt in range(3):
        try:
            return download(url, target, expected, get_token, size)
        except subprocess.CalledProcessError as error:
            failure = error.returncode in (6, 7, 18, 28, 35, 52, 55, 56, 92)
            response = error.returncode == 22 and error.stdout in ('408', '429', '500', '502', '503', '504')
            if attempt == 2 or not (failure or response):
                raise
            if url.startswith('https://lscr.io/v2/linuxserver/webtop/'):
                url = url.replace('https://lscr.io/', 'https://ghcr.io/', 1)
            time.sleep(2 ** attempt)


def fetch(folder, ref, architecture='amd64'):
    repo, pinned = ref.split('@')
    if repo == 'alpine':
        base = 'https://mirror.gcr.io/v2/library/alpine/'
        get_token = None
    else:
        host, name = repo.split('/', 1)
        base = f'https://{host}/v2/{name}/'
        get_token = registry_token(name)

    def blob(kind, value, size=None):
        if not re.fullmatch('sha256:[a-f0-9]{64}', value):
            raise ValueError('Invalid digest')
        target = folder / value[7:]
        download_retry(base + kind + '/' + value, target, value[7:], get_token, size)
        return target

    selected = manifest(json.loads(blob('manifests', pinned).read_bytes()), architecture)
    document = json.loads(blob('manifests', selected['digest']).read_bytes())
    print(repo, document['config']['digest'], sum(item['size'] for item in document['layers']), flush=True)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda item: blob('blobs', item['digest'], item['size']), [document['config'], *document['layers']]))


def fetch_chrome(folder):
    spec = json.loads((ROOT / 'apps.lock.json').read_bytes())['chrome']
    if spec['repository'] != 'linuxserver/proot-apps' or spec['architecture'] != 'amd64':
        raise ValueError('Unexpected Chrome package')
    layer = spec['layer_digest']
    if not re.fullmatch('sha256:[a-f0-9]{64}', layer):
        raise ValueError('Invalid Chrome digest')
    target = folder / layer[7:]
    download_retry('https://ghcr.io/v2/linuxserver/proot-apps/blobs/' + layer, target, layer[7:],
                   registry_token(spec['repository']), spec['layer_size'])
    if target.stat().st_size != spec['layer_size']:
        raise ValueError('Unexpected Chrome layer size')


def prepare_bundle(folder, with_chrome=True, architecture='amd64', with_claude=False):
    if with_claude and (not with_chrome or architecture != 'arm64'):
        raise ValueError('--with-claude requires --arch arm64 and Chrome')
    _, _, packages = pins(architecture)
    alpine_arch = {'arm64': 'aarch64', 'amd64': 'x86_64'}[architecture]
    if folder.is_symlink() or (folder.exists() and reparse_point(folder.lstat())) or folder.resolve().is_relative_to(ROOT):
        raise ValueError('Use a dedicated directory outside the project')
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    profile = 'desktop' if with_claude else 'chrome' if with_chrome else 'base'
    plan = download_plan(folder, architecture, profile)
    if not plan['space_ok']:
        raise ValueError('Insufficient space for downloads plus 64 MiB')
    values = read_env(ROOT / '.env.example')
    try:
        validate(folder, values, architecture)
    except ValueError:
        for key, image in values.items():
            if key.endswith('_IMAGE'):
                fetch(folder, image, architecture)
        for name, expected in packages.items():
            download_retry(f'https://dl-cdn.alpinelinux.org/alpine/v3.22/main/{alpine_arch}/' + name, folder / name, expected)
        validate(folder, values, architecture)
    if with_chrome and architecture == 'arm64':
        if with_claude:
            for spec, url in native_apps.keyring_packages():
                download_retry(url, folder / spec['sha256'], spec['sha256'], size=spec['size'])
        for name in ('chrome', 'claude') if with_claude else ('chrome',):
            spec, url = native_apps.package(name)
            target = folder / spec['sha256']
            download_retry(url, target, spec['sha256'], size=spec['size'])
            if target.stat().st_size != spec['size']:
                raise ValueError('Unexpected package size: ' + name)
    elif with_chrome:
        fetch_chrome(folder)
    print(f'Verified Linux/{architecture} offline bundle', 'with Chrome and Claude' if with_claude else 'with Chrome' if with_chrome else '(base only)')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--arch', choices=('amd64', 'arm64'), default='amd64', help='ARM64 is experimental; use a separate directory')
    parser.add_argument('--base-only', action='store_true', help='Download only the container stack, without Chrome')
    parser.add_argument('--with-claude', action='store_true', help='Include experimental ARM64 Claude Desktop and keyring packages')
    args = parser.parse_args()
    try:
        prepare_bundle(args.folder, not args.base_only, args.arch, args.with_claude)
    except ResumeRefused as error:
        parser.exit(3, f'Offline download failed: {error}\n')
    except (ValueError, OSError, subprocess.CalledProcessError, KeyError) as error:
        parser.exit(1, f'Offline download failed: {error}\n')
