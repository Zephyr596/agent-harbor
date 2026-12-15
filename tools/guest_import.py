"""Guest bootstrap helper sent by the host before project files are available."""
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


def require(condition):
    if not condition:
        raise ValueError('Unexpected import state')


def absent(path):
    return not path.exists() and not path.is_symlink()


def restore(stage, expected):
    require(inspect(stage, expected) == 'configure')
    archive, = stage.glob('harbor-private-*.tar')
    match = re.fullmatch(r'harbor-private-([0-9a-f]{64})\.tar', archive.name)
    require(match and archive.is_file() and not archive.is_symlink())
    archive = archive.rename(stage.parent / archive.name)
    project = stage / 'project'
    template = project.rename(stage.parent / 'template')
    subprocess.run(['./harbor', 'restore', '--archive', archive, project, '--json'], cwd=template,
                   stdin=subprocess.DEVNULL, capture_output=True, check=True)
    for directory in (project / 'desktop').rglob('*'):
        if directory.is_dir() and not directory.is_symlink():
            directory.chmod(0o755)
    require(inspect(stage, expected) == 'install')
    (stage / 'restored.sha256').write_text(match[1])


def receive(target, expected=None):
    require(absent(target))
    with tempfile.TemporaryDirectory(prefix='.harbor-import.', dir=target.parent) as directory:
        stage = Path(directory) / 'bundle'
        stage.mkdir(mode=0o700)
        subprocess.run(['tar', '--no-same-owner', '-xf', '-', '-C', str(stage)], check=True, umask=0o022)
        if expected is not None:
            restore(stage, expected)
        require(absent(target))
        stage.rename(target)


def inspect(target, expected):
    containers = subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], timeout=15).strip()
    if absent(target):
        require(not containers)
        return 'import'
    project = target / 'project'
    for directory in (project, target / 'images'):
        require(directory.resolve() == directory and directory.is_dir())
    manifest = project / 'checksums.sha256'
    require(manifest.is_file() and not manifest.is_symlink())
    with manifest.open('rb') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = stream.read()
        require(hashlib.sha256(data).hexdigest() == expected)
        for line in data.decode().splitlines():
            digest, name = line.split('  ', 1)
            path = project / name
            require(path.resolve() == path and path.is_relative_to(project) and path.is_file())
            require(hashlib.sha256(path.read_bytes()).hexdigest() == digest)
        require(not (project / '.harbor').is_symlink() and absent(project / '.harbor/egress.json'))
        env = project / '.env'
        if not absent(env):
            info = env.lstat()
            require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
                    and info.st_uid == os.getuid() and info.st_nlink == 1)
            return 'install'
        require(not containers)
        for name in ('webtop-data', 'native-data', 'config/sing-box.json', '.harbor/install', '.harbor/pending'):
            require(absent(project / name))
        return 'configure'


def main():
    home = Path.home()
    require(Path.cwd() == home)
    identity = os.open(home / '.harbor-identity', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(identity, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1:] == ['import']:
            receive(home / 'harbor-local')
        elif len(sys.argv) == 3 and sys.argv[1] == 'restore':
            receive(home / 'harbor-local', sys.argv[2])
        elif len(sys.argv) == 3 and sys.argv[1] == 'inspect':
            print(inspect(home / 'harbor-local', sys.argv[2]))
        else:
            raise ValueError('Invalid operation')
    finally:
        os.close(identity)


if __name__ == '__main__':
    main()
