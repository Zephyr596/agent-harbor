"""Validate pinned Linux OCI content and prepare local-only Compose images."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import tarfile
import tempfile
import uuid

IMAGES = {
    'alpine': ('FIREWALL_BASE_IMAGE', 'sha256:812e99317af7009fea987b5ad913e63f8494c2d6e596b59b6ac8b8f91f7766e8'),
    'singbox': ('SINGBOX_IMAGE', 'sha256:fe495f61fca03fdcf0d7186b53744d5d059e83e4e9d918df0628e238f933c0d4'),
    'webtop': ('WEBTOP_IMAGE', 'sha256:f1ff7205e1b31109c6569d1f1327e2bae6fac05e2ec4e3712731530d5fe9a2b4'),
}
MANIFESTS = {
    'alpine': 'sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63',
    'singbox': 'sha256:988b3b5369524452a1ff3ae7ee6d9c2afc675d2d820501d18d20b3ba230a11ad',
    'webtop': 'sha256:3d74249ca7e29573cee8128dcbd303d9ace5697c0e1b02b865d9dbd6f6c55777',
}
PACKAGES = {
    'iptables-1.8.11-r1.apk': 'defe876173d08fe30b664b2d9f60d0237298a639e3a7d0e3f83ac637fd6519db',
    'libmnl-1.0.5-r2.apk': 'e9dc63c95a0c8a263dc7f0705e6f7a2220d632a675ce85db798d33a40b1c1b0b',
    'libnftnl-1.2.9-r0.apk': 'bef674635aec00dca296b8206751245f7664ba10c416f31c01a563af596720ae',
    'libxtables-1.8.11-r1.apk': '5367f1f5c309a0aeede0a08d73af717f582f7a135ff97080aa0e5b7c72fd97af',
}


ARM_IMAGES = {
    'alpine': ('FIREWALL_BASE_IMAGE', 'sha256:062964a69725bb96611dae2ac911a5a1ab3f8d32fe6f096f267d77f09e55a99c'),
    'singbox': ('SINGBOX_IMAGE', 'sha256:92449728f4f0aca1e7583dc8dd8068b57ad80428f3da48253d83d0b9d7462086'),
    'webtop': ('WEBTOP_IMAGE', 'sha256:99df3392d089306f14c743ea2e3eae3eefacddc28070d3dfb9be87412a4291a4'),
}
ARM_MANIFESTS = {
    'alpine': 'sha256:e233f2058b0628266762f745a2c17e623b418e0090f47d223909d1f9a7d4367e',
    'singbox': 'sha256:5b9f53448637c7d3874e571758f0968f2c0959815494aca938569b40a0a4e752',
    'webtop': 'sha256:aacf4892dfc2e4b2f192d418e79305fe456e66b5f3d0c66bc848abd3c41f8c49',
}
ARM_PACKAGES = {
    'iptables-1.8.11-r1.apk': '0a10fe634e3525082a1219487cd044d987ac4a55ed5aa551bf758e81223e1cfb',
    'libmnl-1.0.5-r2.apk': '213a7e87553bed3d9159b2e74d2627885c259883e61714b357949ca806eb1f8d',
    'libnftnl-1.2.9-r0.apk': '6912a5d56b31d3365b8dd0d6339bd70a2bfc9e25dab0c387f77174113c43e664',
    'libxtables-1.8.11-r1.apk': 'e84f0d6b69d4318f297056d00ccbe433e6c7d163fe6767405e373248c42e3e88',
}


def pins(architecture):
    if architecture == 'amd64':
        return IMAGES, MANIFESTS, PACKAGES
    if architecture == 'arm64':
        return ARM_IMAGES, ARM_MANIFESTS, ARM_PACKAGES
    raise ValueError('Unsupported architecture')


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def manifest(index, architecture='amd64'):
    pins(architecture)
    selected, = [item for item in index['manifests'] if item['platform']['os'] == 'linux'
                 and item['platform']['architecture'] == architecture]
    return selected


def matches(service, image_id, architecture='amd64'):
    images, manifests, _ = pins(architecture)
    return image_id in (images[service][1], manifests[service])


def verified(folder, name, expected):
    path = folder / name
    if path.is_symlink() or not path.is_file() or digest(path) != expected:
        raise ValueError('Missing or damaged: ' + name)
    return path


def validate(folder, values, architecture='amd64'):
    images, expected_manifests, packages = pins(architecture)
    manifests = {}
    files = {}
    for service, (key, identity) in images.items():
        pinned = values[key].split('@sha256:')[1]
        index = json.loads(verified(folder, pinned, pinned).read_bytes())
        item = manifest(index, architecture)
        if item['digest'] != expected_manifests[service]:
            raise ValueError('Unexpected platform manifest: ' + service)
        manifests[service] = item
        name = item['digest'][7:]
        files[name] = verified(folder, name, name)
        document = json.loads(files[name].read_bytes())
        if document['config']['digest'] != identity:
            raise ValueError('Unexpected image ID: ' + service)
        for blob in [document['config'], *document['layers']]:
            name = blob['digest'][7:]
            files[name] = verified(folder, name, name)
    for name, expected in packages.items():
        verified(folder, name, expected)
    return manifests, files


def archive(target, manifests, files, tags):
    entries = []
    for service, item in manifests.items():
        tag = tags[service]
        entries.append(dict(item, annotations={'io.containerd.image.name': 'docker.io/' + tag,
                                              'org.opencontainers.image.ref.name': tag}))
    index = {'schemaVersion': 2, 'mediaType': 'application/vnd.oci.image.index.v1+json', 'manifests': entries}
    with tarfile.open(target, 'x', dereference=True) as bundle:
        for name, content in [('oci-layout', {'imageLayoutVersion': '1.0.0'}), ('index.json', index)]:
            data = json.dumps(content).encode()
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            bundle.addfile(entry, io.BytesIO(data))
        for name, path in files.items():
            bundle.add(path, 'blobs/sha256/' + name, recursive=False)


def native_directory(root, name, create=False):
    if name not in ('projects', 'downloads', 'chrome', 'claude'):
        raise ValueError('Invalid workspace directory')
    base = root / 'native-data'
    for directory in (base, base / name):
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or directory.is_mount()):
            raise ValueError('Unsafe native directory')
    return base / name


def project_mounts(root, create=False):
    projects = native_directory(root, 'projects', create)
    downloads = native_directory(root, 'downloads', create)
    placeholder = projects / 'Downloads'
    if create:
        placeholder.mkdir(mode=0o700, exist_ok=True)
    if placeholder.is_symlink() or not placeholder.is_dir() or placeholder.is_mount() or any(placeholder.iterdir()):
        raise ValueError('Refusing to hide or redirect project downloads')
    return {'/config/projects': projects, '/config/projects/Downloads': downloads}


def desktop_mounts(root):
    previous = root / 'webtop-data/projects'
    if (previous.is_symlink() or not previous.is_dir() or previous.is_mount()
            or any(child.name != 'Downloads' or child.is_symlink() or not child.is_dir()
                   or child.is_mount() or any(child.iterdir()) for child in previous.iterdir())):
        raise ValueError('Refusing to hide existing desktop files')
    mounts = project_mounts(root, create=True)
    mounts['/run/harbor-panel'] = panel_directory(root)
    return [{'type': 'bind', 'source': str(source), 'target': target, 'read_only': target == '/run/harbor-panel',
             'bind': {'create_host_path': False}} for target, source in mounts.items()]


def panel_directory(root):
    directory = root / '.harbor/native-panel'
    if directory.resolve() != directory or directory.is_mount():
        raise ValueError('Invalid native panel directory')
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Unsafe native panel permissions')
    return directory


def install(root, folder, values, docker, compose, progress, architecture='amd64'):
    if architecture == 'arm64' and values.get('FILE_MANAGER_PATH', '/config/projects') != '/config/projects':
        raise ValueError('Native workspace requires /config/projects')
    tags = load_images(root, folder, values, docker, progress, architecture)
    start_local(root, tags, compose, progress, architecture)


def load_images(root, folder, values, docker, progress, architecture):
    progress('verify_offline')
    images, _, packages = pins(architecture)
    manifests, files = validate(folder, values, architecture)
    suffix = uuid.uuid4().hex
    tags = {service: f'agent-harbor/{service}:{suffix}' for service in (*images, 'firewall')}

    def checked(*args):
        result = docker(*args, timeout=1800)
        if result.returncode:
            raise ValueError('Docker failed: ' + args[0])
        return result.stdout.strip()

    with tempfile.TemporaryDirectory(dir=root / '.harbor') as temp:
        stage = Path(temp)
        source = stage / 'source'
        source.mkdir()
        for name, expected in packages.items():
            shutil.copyfile(folder / name, source / name)
            verified(source, name, expected)
        for name in ('start.sh', 'check.sh'):
            shutil.copyfile(root / 'firewall' / name, source / name)
        target = stage / 'images.tar'
        archive(target, manifests, files, tags)
        progress('load_offline')
        checked('load', '--input', str(target))
        for service in images:
            if not matches(service, checked('image', 'inspect', '--format', '{{.Id}}', tags[service]), architecture):
                raise ValueError('Wrong loaded image')
        progress('firewall_offline')
        builder = checked('create', '--pull=never', '--network=none', '--mount',
                          f'type=bind,src={source},dst=/source,readonly', tags['alpine'], 'sh', '-ec',
                          'apk add --no-network --repositories-file /dev/null /source/*.apk; '
                          'cp /source/*.sh /; chmod 755 /start.sh')
        try:
            checked('start', '-a', builder)
            if checked('inspect', '--format', '{{.State.ExitCode}}', builder) != '0':
                raise ValueError('Offline firewall failed')
            checked('commit', '--change', 'ENTRYPOINT ["/start.sh"]', '--change', 'CMD []', builder, tags['firewall'])
        finally:
            checked('rm', '-f', builder)
    return tags


def start_local(root, tags, compose, progress, architecture, *, temporary=False, workspace=None):
    with tempfile.TemporaryDirectory(dir=root / '.harbor') as temp:
        override = Path(temp) / 'offline.json'
        services = {service: {'image': tags[service], 'pull_policy': 'never'}
                    for service in ('firewall', 'singbox', 'webtop')}
        if architecture == 'arm64' or temporary:
            for service in services.values():
                service['restart'] = 'no'
        if architecture == 'arm64':
            services['webtop']['environment'] = {'HARBOR_NATIVE_APPS': 'arm64'}
            services['webtop']['volumes'] = desktop_mounts(workspace or root)
        if workspace is not None:
            if not temporary:
                raise ValueError('Separate workspace requires explicit session startup')
            services['webtop'].setdefault('volumes', []).append({
                'type': 'bind', 'source': str(workspace / 'webtop-data'), 'target': '/config',
                'bind': {'create_host_path': False}})
        override.write_text(json.dumps({'services': services}))
        progress('up_offline')
        if compose('-f', str(override), 'up', '-d', '--pull', 'never', '--no-build', '--no-recreate', timeout=1800).returncode:
            raise ValueError('Offline startup failed')
