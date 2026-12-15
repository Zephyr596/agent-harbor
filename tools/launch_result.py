"""Bounded, private last-failure indicators for the two native panel applications."""
import os
from pathlib import Path
import stat
import tempfile

APP_NAMES = ('chrome', 'claude')
EXIT_CODES = {'preflight': 40, 'package': 41, 'keyring_input': 42, 'keyring_start': 43,
              'container': 44, 'process': 45, 'cancelled': 46}
REASONS = frozenset(EXIT_CODES) | {'launcher', 'unknown'}


def classify(code):
    return next((name for name, value in EXIT_CODES.items() if value == code), 'unknown')


def safe_directory(directory):
    try:
        info = directory.lstat()
        return (directory.resolve() == directory and stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                and not info.st_mode & 0o077)
    except OSError:
        return False


def read(directory):
    failures = {}
    if not safe_directory(directory):
        return failures
    for app in APP_NAMES:
        path = directory / ('last-failure-' + app)
        try:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                    or info.st_mode & 0o077 or info.st_size > 32):
                continue
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
                reason = stream.read(33).decode('ascii')
            if reason in REASONS:
                failures[app] = reason
        except (OSError, UnicodeError):
            continue
    return failures


def record(directory, app, reason):
    if app not in APP_NAMES or (reason is not None and reason not in REASONS):
        raise ValueError('Invalid failure category')
    if not safe_directory(directory):
        return False
    path = directory / ('last-failure-' + app)
    try:
        if reason is None:
            path.unlink(missing_ok=True)
        else:
            with tempfile.TemporaryDirectory(dir=directory) as stage:
                temporary = Path(stage) / 'result'
                with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as output:
                    output.write(reason)
                os.replace(temporary, path)
        return True
    except OSError:
        return False
