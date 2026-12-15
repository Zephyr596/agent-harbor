"""Open a loopback desktop in an isolated, short-lived host browser profile."""
import base64
import hashlib
import os
from pathlib import Path
import platform
import socket
import ssl
import subprocess
import tempfile
import threading


def element(data, offset, tag):
    if offset + 2 > len(data) or data[offset] != tag:
        raise ValueError('Unexpected certificate field')
    size = data[offset + 1]
    start = offset + 2
    if size >= 128:
        count = size & 127
        if not 1 <= count <= 3 or start + count > len(data) or not data[start]:
            raise ValueError('Invalid certificate length')
        size = int.from_bytes(data[start:start + count], 'big')
        if size < 128:
            raise ValueError('Noncanonical certificate length')
        start += count
    if not size or start + size > len(data):
        raise ValueError('Truncated certificate')
    return start, start + size


def public_key_pin(der):
    start, end = element(der, 0, 0x30)
    if end != len(der):
        raise ValueError('Unexpected certificate suffix')
    start, end = element(der, start, 0x30)
    body = der[start:end]
    offset = 0
    if body[0] == 0xa0:
        _, offset = element(body, offset, 0xa0)
    for tag in (0x02, 0x30, 0x30, 0x30, 0x30):
        _, offset = element(body, offset, tag)
    start, end = element(body, offset, 0x30)
    _, bits = element(body, start, 0x30)
    _, limit = element(body, bits, 0x03)
    if limit != end:
        raise ValueError('Unexpected public key')
    return base64.b64encode(hashlib.sha256(body[offset:end]).digest()).decode('ascii')


def executable():
    candidates = []
    if platform.system() == 'Darwin':
        candidates.append(Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'))
    elif platform.system() == 'Windows':
        for browser in ('Microsoft/Edge/Application/msedge.exe', 'Google/Chrome/Application/chrome.exe'):
            for variable in ('ProgramFiles', 'ProgramFiles(x86)'):
                folder = Path(os.environ.get(variable, ''))
                if folder.is_absolute():
                    candidates.append(folder / browser)
    for path in candidates:
        if path.is_file() and path.resolve() == path and os.access(path, os.X_OK):
            return path
    raise FileNotFoundError('No supported system browser')


def verify_endpoint(port, certificate):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError('Invalid loopback port')
    expected = ssl.PEM_cert_to_DER_cert(certificate)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection(('127.0.0.1', port), timeout=3) as connection:
        with context.wrap_socket(connection) as session:
            if session.getpeercert(binary_form=True) != expected:
                raise ValueError('Desktop certificate changed')
    return public_key_pin(expected)


def command(browser, directory, pin, port):
    return [str(browser), '--user-data-dir=' + str(directory), '--disable-extensions', '--disable-sync',
            '--disable-background-networking', '--no-default-browser-check', '--disable-background-mode',
            '--ignore-certificate-errors-spki-list=' + pin, f'--app=https://127.0.0.1:{port}/']


def launch(port, certificate, owner):
    try:
        if owner.poll() is not None:
            return False
        browser = executable()
        pin = verify_endpoint(port, certificate)
        profile = tempfile.TemporaryDirectory(prefix='harbor-viewer-')
        try:
            if owner.poll() is not None:
                profile.cleanup()
                return False
            process = subprocess.Popen(command(browser, profile.name, pin, port), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=browser.parent)
        except BaseException:
            profile.cleanup()
            raise
    except (OSError, ValueError, subprocess.SubprocessError):
        return False

    def release():
        process.wait()
        profile.cleanup()

    threading.Thread(target=release, daemon=False).start()
    return True
