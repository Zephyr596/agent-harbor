"""Assemble an unsigned local launcher from verified open-source files."""
import argparse
from pathlib import Path
import plistlib
import shutil

import package_release


def build(root, output):
    output = output.resolve()
    if not output.is_dir() or output.is_relative_to(root.resolve()):
        raise ValueError('Choose an existing output directory outside the source tree')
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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    try:
        print(build(package_release.ROOT, args.output))
    except (ValueError, OSError) as error:
        parser.exit(1, f'Cannot build local app: {error}\n')
