"""Assemble an unsigned local app or drag-to-Applications disk image."""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile

import package_release


def output_directory(root, output):
    output = output.resolve()
    if not output.is_dir() or output.is_relative_to(root.resolve()):
        raise ValueError('Choose an existing output directory outside the source tree')
    return output


def build(root, output):
    output = output_directory(root, output)
    bundle = output / 'Agent Harbor.app'
    bundle.mkdir(mode=0o700)
    try:
        contents = bundle / 'Contents'
        project = contents / 'Resources/project'
        for name, data, mode in package_release.public_files(root):
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as target:
                target.write(data)
            path.chmod(mode)
        launcher = contents / 'MacOS/AgentHarbor'
        launcher.parent.mkdir()
        launcher.write_bytes((project / 'mac/Launch.sh').read_bytes())
        launcher.chmod(0o755)
        metadata = dict(CFBundlePackageType='APPL', CFBundleExecutable=launcher.name,
                        CFBundleIdentifier='org.agent-harbor.local', CFBundleName='Agent Harbor',
                        CFBundleVersion='1', CFBundleShortVersionString='0.1.0', LSUIElement=True)
        (contents / 'Info.plist').write_bytes(plistlib.dumps(metadata))
    except BaseException:
        shutil.rmtree(bundle)
        raise
    return bundle


def build_dmg(root, output):
    output = output_directory(root, output)
    image = output / 'Agent Harbor-arm64.dmg'
    if image.exists() or image.is_symlink():
        raise FileExistsError(image)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        stage = Path(temp) / 'volume'
        stage.mkdir()
        build(root, stage)
        (stage / 'Applications').symlink_to('/Applications', target_is_directory=True)
        candidate = Path(temp) / image.name
        subprocess.run(['/usr/bin/hdiutil', 'create', '-srcfolder', str(stage), '-volname', 'Agent Harbor',
                        '-format', 'UDZO', str(candidate)], stdout=subprocess.DEVNULL, check=True)
        subprocess.run(['/usr/bin/hdiutil', 'verify', str(candidate)], stdout=subprocess.DEVNULL, check=True)
        os.link(candidate, image)
    return image


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--dmg', action='store_true', help='Build a DMG on macOS')
    args = parser.parse_args()
    try:
        builder = build_dmg if args.dmg else build
        print(builder(package_release.ROOT, args.output))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Cannot build local app: {error}\n')
