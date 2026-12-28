#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install a trusted Libitina BuildTool IMG or Wise archive bundle from a live session."""

import argparse
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import ctypes
from dataclasses import dataclass, field, replace
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid


MIB = 1024 * 1024
ESP = 'C12A7328-F81F-11D2-BA4B-00A0C93EC93B'
BIOS_BOOT = '21686148-6449-6E6F-744E-656564454649'
LINUX = '0FC63DAF-8483-4772-8E79-3D69D8477DE4'
HOME = '5EFCE933-A09B-456D-9A5C-3885F4120FDE'
EXTENDED = {'5', 'f', '85'}
GRUB_TARGETS = {'amd64': ('x86_64-efi', 'grubx64.efi'),
                'arm64': ('arm64-efi', 'grubaa64.efi')}
NETWORK_UNIT = 'etc/systemd/system/libitina-recovery-network.service'
RECOVERY_ENV = 'EFI/Libitina/recovery.env'
INSTALL_OUTPUT = ContextVar('install_output', default=None)


INSTALL_PROGRESS = ContextVar('install_progress', default=None)
CURRENT_STAGE = ContextVar('install_stage', default=('', 0.0, 0.0))


INSTALL_PREPARE = ('Preparing installation', 0)
INSTALL_PARTITION = ('Partitioning the disk', 0.12)
INSTALL_EXTRACT = ('Extracting the system archive', 0.38, 0.88)
INSTALL_BOOT = ('Configuring the system and bootloader', 0.88)
INSTALL_VERIFY = ('Flushing and verifying disk writes', 0.97)
UPDATE_PREPARE = ('Preparing the update', 0)
UPDATE_HOME = ('Expanding the home partition', 0.12)
UPDATE_SAVE = ('Saving system settings', 0.18)
UPDATE_SYSTEM = ('Writing the updated system', 0.25, 0.77)
UPDATE_CONFIGURE = ('Configuring the updated system', 0.77)
UPDATE_RECOVERY = ('Writing RecoveryOS', 0.86, 0.95)
UPDATE_FINISH = ('Finalizing the update', 0.97)

def stage(name, start, end=None):
    CURRENT_STAGE.set((name, start, start if end is None else end))
    work_progress(0)


def work_progress(fraction):
    callback = INSTALL_PROGRESS.get()
    if callback is not None:
        name, start, end = CURRENT_STAGE.get()
        callback(name, start + (end - start) * min(1, fraction))



def report(message, *, error=False, flush=False):
    output = INSTALL_OUTPUT.get()
    if output is None:
        print(message, file=sys.stderr if error else sys.stdout, flush=flush)
    else:
        output(message)


class InstallError(Exception):
    pass


class InstallCancelled(InstallError):
    pass


@dataclass(frozen=True)
class Volume:
    role: str
    node: str
    size: int
    uuid: str
    partuuid: str


@dataclass
class Image:
    volumes: dict
    arch: str
    rootless: bool
    system_archive: Path | None = None


@dataclass(frozen=True)
class Allocation:
    role: str
    number: int
    start: int
    size: int
    kind: str
    guid: str = ''

    @property
    def end(self):
        return self.start + self.size


@dataclass
class Plan:
    disk: str
    sector: int
    scheme: str
    replace: bool
    parts: list = field(default_factory=list)
    update: bool = False

    def script(self):
        lines = [] if not self.replace else [f'label: {self.scheme}', 'unit: sectors', '']
        for part in self.parts:
            node = partition_node(self.disk, part.number)
            entry = f'{node} : start={part.start}, size={part.size}, type={part.kind}'
            if part.guid:
                entry += f', uuid={part.guid}, name="Libitina {part.role}"'
            lines.append(entry)
        return '\n'.join(lines) + '\n'


@dataclass(frozen=True)
class ExistingBoot:
    mode: str = ''
    title: str = ''
    uuid: str = ''
    path: str = ''


def command(*args, capture=False, check=True, input_text=None, quiet=False, observe=None):
    output = INSTALL_OUTPUT.get()
    argv = tuple(map(str, args))
    env = {**os.environ, 'LC_ALL': 'C'}
    if (output is not None or observe is not None) and not (capture or quiet) and input_text is None:
        with subprocess.Popen(argv, text=True, errors='replace', stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env) as process:
            for line in process.stdout:
                if line.strip():
                    if output is not None:
                        output(line.rstrip())
                    if observe is not None:
                        observe(line)
            result = subprocess.CompletedProcess(argv, process.wait())
    else:
        result = subprocess.run(argv, text=True, input=input_text, check=False, env=env,
                                stdin=subprocess.DEVNULL if output is not None and input_text is None else None,
                                stdout=subprocess.PIPE if capture or quiet else None,
                                stderr=subprocess.PIPE if capture or quiet else None)
    if check and result.returncode:
        detail = (result.stderr or result.stdout or '').strip()
        raise InstallError(f'{Path(args[0]).name} exited with status {result.returncode}'
                           + (f'\n{detail}' if detail else ''))
    return result


def require(packages):
    missing = {package for tool, package in packages.items() if not shutil.which(tool)}
    if missing:
        raise InstallError('Install the required Ubuntu packages with sudo apt install '
                           + ' '.join(sorted(missing)))


def partition_node(disk, number):
    return f'{disk}{"p" if disk[-1].isdigit() else ""}{number}'


def number_of(node):
    return int(re.search(r'\d+$', node).group())


def table(device):
    result = command('sfdisk', '--json', device, capture=True, check=False)
    if result.returncode:
        if 'does not contain a recognized partition table' in result.stderr:
            return None
        raise InstallError(f'Could not read the partition table on {device}\n{result.stderr.strip()}')
    return json.loads(result.stdout)['partitiontable']


def properties(device):
    result = command('blkid', '-p', '-o', 'export', device, capture=True, check=False)
    if result.returncode not in (0, 2):
        raise InstallError(f'Could not identify the filesystem on {device}')
    return dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)


def identifier(device, key):
    value = properties(device).get(key, '')
    if not re.fullmatch(r'[A-Fa-f0-9-]+', value):
        raise InstallError(f'Could not read {key} on {device}')
    return value


def block_devices():
    columns = 'PATH,TYPE,SIZE,MODEL,TRAN,RO,RM,MOUNTPOINTS,MAJ:MIN'
    return json.loads(command('lsblk', '--json', '--bytes', '--tree', '--output', columns,
                              capture=True).stdout)['blockdevices']


def walk(device):
    yield device
    for child in device.get('children', []):
        yield from walk(child)


RECOVERY_BASE = Path('/run/recovery-overlay/base')


def ota_boot_disk():
    args = Path('/proc/cmdline').read_text().split()
    roots = [arg.removeprefix('root=PARTUUID=') for arg in args
             if arg.startswith('root=PARTUUID=')]
    if len(roots) != 1 or not re.fullmatch(r'[0-9a-fA-F-]+', roots[0]):
        raise InstallError('Could not identify the booted RecoveryOS partition')
    recovery = Path('/dev/disk/by-partuuid', roots[0].lower()).resolve(strict=True)
    info = recovery.stat()
    if not stat.S_ISBLK(info.st_mode) or RECOVERY_BASE.stat().st_dev != info.st_rdev:
        raise InstallError('OTA requires a running RecoveryOS partition')
    for disk in block_devices():
        if disk['type'] == 'disk' and any(
                part['type'] == 'part' and part['path'] == str(recovery) for part in walk(disk)):
            return disk['path'], str(recovery)
    raise InstallError('Could not identify the disk containing the booted RecoveryOS')


def disk_snapshot(path, *, booted_recovery=None):
    disk = next((device for device in block_devices()
                 if device['path'] == path and device['type'] == 'disk'), None)
    if disk is None or disk['ro'] or not disk['size']:
        raise InstallError(f'{path} is no longer an available writable disk')
    return disk_identity(disk, booted_recovery=booted_recovery)


def disk_identity(disk, *, booted_recovery=None):
    for device in walk(disk):
        holders = Path('/sys/dev/block') / device['maj:min'] / 'holders'
        mounts = {path for path in device.get('mountpoints') or [] if path}
        if device['path'] == booted_recovery:
            mounts.discard(str(RECOVERY_BASE))
        if (mounts or device['type'] not in ('disk', 'part')
                or (holders.is_dir() and any(holders.iterdir()))):
            raise InstallError(f'{device["path"]} is mounted, active swap, or used by another device. '
                               'Choose an unused disk or deactivate it from the live session.')
    sysfs = Path('/sys/dev/block') / disk['maj:min']
    sequence = sysfs / 'diskseq'
    return disk['maj:min'], disk['size'], sequence.read_text() if sequence.exists() else ''


@contextmanager
def lock_disk(identity):
    number = identity[0].replace(':', '-')
    with open(f'/run/lock/libitina-install-{number}.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise InstallError('Another Libitina installer is using this disk') from error
        yield


def choose_disk():
    disks = [disk for disk in block_devices()
             if disk['type'] == 'disk' and disk['size'] and not disk['ro']]
    if not disks:
        raise InstallError('No writable whole disks found')
    for index, disk in enumerate(disks, 1):
        busy = any(any(device.get('mountpoints') or []) or device['type'] not in ('disk', 'part')
                   for device in walk(disk))
        status = ' [in use]' if busy else ''
        model = (disk.get('model') or '').strip()
        print(f'{index}. {disk["path"]}  {disk["size"] / 1024**3:.2f} GiB  {model}{status}')
    selection = input('Target disk number or device path: ').strip()
    if selection.isdecimal() and 1 <= int(selection) <= len(disks):
        return disks[int(selection) - 1]['path']
    path = str(Path(selection).resolve())
    if path in {disk['path'] for disk in disks}:
        return path
    raise InstallError('Select a listed whole disk')


@contextmanager
def mount(device, target, options=None, *, filesystem=None):
    target.mkdir(parents=True, exist_ok=True)
    args = ['-o', options] if options else []
    if filesystem:
        args.extend(('-t', filesystem))
    command('mount', *args, device, target)
    try:
        yield target
    finally:
        command('umount', target)


@contextmanager
def attached_image(path):
    loop = command('losetup', '--find', '--show', '--read-only', '--partscan', path,
                   capture=True).stdout.strip()
    try:
        command('udevadm', 'settle')
        yield loop
    finally:
        command('losetup', '--detach', loop)
        command('udevadm', 'settle')


def image_info(loop, work):
    layout = table(loop)
    entries = (layout or {}).get('partitions', [])
    if (not layout or layout['label'] != 'gpt' or len(entries) not in (3, 4)
            or [number_of(entry['node']) for entry in entries] != list(range(1, len(entries) + 1))):
        raise InstallError('Expected a raw BuildTool GPT image with FAT, system, optional recovery and home')
    roles = ['fat', 'system', 'home'] if len(entries) == 3 else ['fat', 'system', 'recovery', 'home']
    filesystems = {'fat': ('vfat', 'DEBEFI'), 'system': ('ext4', 'DEBROOT'),
                   'home': ('ext4', 'DEBHOME'), 'recovery': ('squashfs', None)}
    volumes = {}
    for role, entry in zip(roles, entries):
        node = entry['node']
        probe = properties(node)
        filesystem, label = filesystems[role]
        if probe.get('TYPE') != filesystem or (label and probe.get('LABEL') != label):
            raise InstallError(f'{node} is missing the expected BuildTool {role} filesystem')
        volumes[role] = Volume(role, node, entry['size'] * layout['sectorsize'],
                               probe.get('UUID', ''), entry['uuid'].lower())
    with mount(volumes['system'].node, work / 'inspect', 'ro,noload,nodev,nosuid,noexec') as root:
        metadata = json.loads((root / 'etc/libitina-info').read_text())
        rootless = (root / 'etc/initramfs-tools/scripts/libitina-rootless').is_file()
        if not list((root / 'boot').glob('vmlinuz-*')):
            raise InstallError('The image does not contain a main system kernel')
        if 'recovery' in volumes and not all((root / path).is_file() for path in
                ('boot/recovery/vmlinuz', 'boot/recovery/initrd.img', 'etc/grub.d/41_recovery')):
            raise InstallError('The image is missing its RecoveryOS boot files')
    if rootless:
        with mount(volumes['home'].node, work / 'inspect', 'ro,noload,nodev,nosuid,noexec') as home:
            if any((home / name).exists() for name in ('upper', 'work', 'home')):
                raise InstallError('Use a freshly generated rootless IMG. This image already contains an overlay.')
    arch = metadata.get('target_architecture')
    if arch not in GRUB_TARGETS:
        raise InstallError(f'Unsupported BuildTool architecture {arch!r}')
    return Image(volumes, arch, rootless)


def bundled_image():
    for medium in ('/run/live/medium', '/lib/live/mount/medium'):
        manifest = Path(medium) / 'wise/libitina-info'
        if manifest.is_file():
            return manifest
    return None


def read_bundle(path, work, *, verify, source_root=None, extract_recovery=True):
    def member(name):
        filename = path.with_name(name).resolve(strict=True)
        if source_root is not None and not filename.is_relative_to(source_root):
            raise InstallError('Bundle members must stay inside the source directory')
        if not filename.is_file():
            raise InstallError(f'Expected a regular bundle file at {filename}')
        return filename

    manifest = member('libitina-info')
    metadata = json.loads(manifest.read_text())
    bundle = metadata.get('wise_bundle', {})
    if bundle.get('version') != 1:
        raise InstallError('Expected a BuildTool Wise bundle with its libitina-info manifest')
    arch = metadata['target_architecture']
    rootless = metadata['is_rootless']
    recovery = metadata['has_recovery']
    if arch not in GRUB_TARGETS or type(rootless) is not bool or type(recovery) is not bool:
        raise InstallError('Invalid architecture or layout in the Wise bundle manifest')
    roles = ('fat', 'system', 'recovery', 'home') if recovery else ('fat', 'system', 'home')
    volumes = {}
    for role in roles:
        spec = bundle['volumes'][role]
        size = spec['size']
        if type(size) is not int or size < MIB or size % 512:
            raise InstallError(f'Invalid {role} partition size in the Wise bundle')
        fsuuid = spec['uuid']
        if role != 'recovery' and not re.fullmatch(r'[a-fA-F0-9-]+', fsuuid):
            raise InstallError(f'Invalid {role} filesystem UUID in the Wise bundle')
        partuuid = str(uuid.UUID(spec['partuuid']))
        volumes[role] = Volume(role, '', size, fsuuid, partuuid)
    archive = member('system.tar.gz')
    files = [archive, member('recovery.tar.gz')] if recovery else [archive]
    fingerprints = []
    for filename in files:
        info = filename.stat()
        if not stat.S_ISREG(info.st_mode):
            raise InstallError(f'Expected a regular archive at {filename}')
        fingerprints.append((info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        if verify:
            report(f'Checking {filename.name}…', flush=True)
            with filename.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            if digest != bundle['sha256'][filename.name]:
                raise InstallError(f'{filename.name} does not match the Wise bundle manifest')
    if recovery and extract_recovery:
        squashfs = work / 'bundle-recovery.squashfs'
        if verify:
            with squashfs.open('xb') as output:
                result = subprocess.run(
                    ['tar', '-xOzf', str(files[1]), '--occurrence=1', 'recovery.squashfs'],
                    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.PIPE, check=False)
            if result.returncode or not 0 < squashfs.stat().st_size <= volumes['recovery'].size:
                raise InstallError('Could not read the RecoveryOS filesystem from recovery.tar.gz')
        previous = volumes['recovery']
        volumes['recovery'] = Volume('recovery', str(squashfs), previous.size, '', previous.partuuid)
    return Image(volumes, arch, rootless, archive), (metadata, tuple(fingerprints))


def extract_system(archive, root):
    report('Extracting the LibitinaOS system archive…', flush=True)
    options = ('--extract', '--gzip', '--directory', root, '--numeric-owner',
               '--same-permissions', '--acls', '--xattrs', '--xattrs-include=*')
    if INSTALL_PROGRESS.get() is None:
        command('tar', *options, '--file', archive)
        return
    total = archive.stat().st_size
    with archive.open('rb') as stream, tempfile.TemporaryFile() as errors:
        with subprocess.Popen(['tar', *map(str, options), '--file', '-'],
                              stdin=subprocess.PIPE, stderr=errors) as tar:
            last_update = time.monotonic()
            try:
                while chunk := stream.read(MIB):
                    tar.stdin.write(chunk)
                    now = time.monotonic()
                    if now - last_update >= .5:
                        work_progress(stream.tell() / total)
                        last_update = now
            except BrokenPipeError:
                pass
            finally:
                try:
                    tar.stdin.close()
                except BrokenPipeError:
                    pass
            if tar.wait():
                errors.seek(0)
                raise InstallError(f'Could not extract the system archive. {errors.read().decode(errors="replace").strip()}')
    work_progress(1)


@dataclass(frozen=True)
class ImageSource:
    path: Path
    windows_partition: str = ''

    @contextmanager
    def open(self, work, expected=None):
        with ExitStack() as stack:
            path = self.path
            source_root = None
            if self.windows_partition:
                root = stack.enter_context(mount(
                    self.windows_partition, work / 'windows-source',
                    'ro,nodev,nosuid,noexec,norecover', filesystem='ntfs-3g'))
                path = (root / path).resolve(strict=True)
                source_root = root.resolve()
                if not path.is_relative_to(source_root):
                    raise InstallError('The image path must stay inside the Windows source partition')
            if path.name == 'libitina-info' or path.name.endswith('.tar.gz'):
                if path.name not in ('libitina-info', 'system.tar.gz'):
                    raise InstallError('Choose the system.tar.gz or libitina-info from a Wise bundle')
                require({'tar': 'tar', 'gzip': 'gzip'})
                image, fingerprint = read_bundle(path, work, verify=expected is None,
                                                 source_root=source_root)
                if expected is not None and fingerprint != expected:
                    raise InstallError('The archive bundle changed between reads')
                yield image, fingerprint
                return
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                raise InstallError('Select a regular raw BuildTool IMG file')
            loop = stack.enter_context(attached_image(path))
            image = image_info(loop, work)
            volumes = tuple((volume.role, volume.size, volume.uuid, volume.partuuid)
                            for volume in image.volumes.values())
            fingerprint = (info.st_size, info.st_mtime_ns, image.arch, image.rootless, volumes)
            if expected is not None and expected != fingerprint:
                raise InstallError('The source image changed between reads')
            yield image, fingerprint



@contextmanager
def open_ota_bundle(home, work, expected=None, *, home_root=None):
    with ExitStack() as stack:
        if home_root is None:
            verify_partition(home.node, home.partuuid, home.size)
            home_root = stack.enter_context(mount(
                home.node, work / 'ota-source', 'ro,noload,nodev,nosuid,noexec'))
        source = (home_root / 'ota').resolve(strict=True)
        if not source.is_relative_to(home_root.resolve()):
            raise InstallError('The OTA bundle must be in the home partition’s ota directory')
        image, fingerprint = read_bundle(source / 'libitina-info', work, verify=expected is None,
                                         source_root=source, extract_recovery=False)
        if expected is not None and fingerprint != expected:
            raise InstallError('The OTA bundle changed between reads')
        yield image, fingerprint


def align(sector, step):
    return (sector + step - 1) // step * step


def gaps(first, limit, entries):
    for entry in sorted(entries, key=lambda item: item['start']):
        start = entry['start']
        if first < min(limit, start):
            yield first, min(limit, start)
        first = max(first, start + entry['size'])
    if first < limit:
        yield first, limit


def place(roles, first, limit, step, *, ebr=False, expand_home=False):
    extents = []
    for role, sectors, kind in roles:
        first = align(first + (step if ebr else 0), step)
        extents.append((role, first, sectors, kind))
        first += sectors
    if first > limit:
        return []
    if expand_home and extents and extents[-1][0] == 'home':
        role, start, _, kind = extents[-1]
        extents[-1] = (role, start, limit - start, kind)
    return extents


def partition_plan(disk, size, sector, existing, replace, mode, image):
    scheme = 'gpt' if replace or existing is None else existing['label']
    if scheme not in ('gpt', 'dos'):
        raise InstallError(f'Partition table {scheme!r} is unsupported')
    if sector not in (512, 4096) or (existing and existing['sectorsize'] != sector):
        raise InstallError('Unsupported disk logical sector size')
    if not replace and existing is None:
        raise InstallError('The disk has no partition table. Choose replace disk to initialize it.')
    if mode == 'uefi' and scheme != 'gpt':
        raise InstallError('UEFI installation requires a GPT target. Boot the live USB in BIOS mode for legacy Windows.')
    plan = Plan(disk, sector, scheme, replace)
    step = MIB // sector
    entries = [] if replace else existing.get('partitions', [])
    roles = []
    if mode == 'bios' and scheme == 'gpt':
        if any(item['type'].upper() == BIOS_BOOT for item in entries):
            raise InstallError('The disk already has a BIOS Boot Partition. Its GRUB installation requires manual integration.')
        roles.append(('bios-boot', step, BIOS_BOOT))
    for role, volume in image.volumes.items():
        if role == 'fat' and mode == 'bios' and 'recovery' not in image.volumes:
            continue
        if role == 'fat':
            kind = 'c' if scheme == 'dos' else (ESP if mode == 'uefi' else LINUX)
        elif scheme == 'dos':
            kind = '83'
        else:
            kind = HOME if role == 'home' and image.rootless else LINUX
        roles.append((role, (volume.size + sector - 1) // sector, kind))
    first = step
    limit = size // sector
    if scheme == 'gpt':
        first = max(first, existing.get('firstlba', 0)) if not replace else first
        limit = min(limit, existing.get('lastlba', limit - step - 1) + 1) if not replace else limit - step
    else:
        limit = min(limit, 2**32)
    primary = [entry for entry in entries if scheme == 'gpt' or number_of(entry['node']) <= 4]
    used = {number_of(entry['node']) for entry in primary}
    numbers = [number for number in range(1, (129 if scheme == 'gpt' else 5))
               if number not in used]
    free = list(gaps(first, limit, primary))
    expand_home = image.system_archive is not None
    if expand_home:
        free.sort(key=lambda gap: gap[1] - gap[0], reverse=True)
    extents = []
    if len(numbers) >= len(roles):
        for start, end in free:
            extents = place(roles, start, end, step, expand_home=expand_home)
            if extents:
                break
    if not extents and scheme == 'dos':
        extended = next((entry for entry in primary if entry['type'].lower() in EXTENDED), None)
        logical = [entry for entry in entries if number_of(entry['node']) > 4]
        if extended:
            start = max([extended['start']] + [part['start'] + part['size'] for part in logical])
            extents = place(roles, start, extended['start'] + extended['size'], step,
                            ebr=True, expand_home=expand_home)
            first_number = max([4] + [number_of(part['node']) for part in logical]) + 1
            numbers = range(first_number, first_number + len(roles))
        elif numbers:
            for start, end in free:
                start = align(start, step)
                extents = place(roles, start, end, step, ebr=True, expand_home=expand_home)
                if extents:
                    extended_end = extents[-1][1] + extents[-1][2]
                    plan.parts.append(Allocation('extended', numbers[0], start,
                                                 extended_end - start, 'f'))
                    numbers = range(5, 5 + len(roles))
                    break
    if not extents:
        needed = sum(length for _, length, _ in roles) * sector / 1024**3
        raise InstallError(f'No usable contiguous space or partition slots. '
                           f'This image needs {needed:.2f} GiB plus alignment.')
    plan.parts.extend(Allocation(role, number, start, length, kind,
                                 str(uuid.uuid4()) if scheme == 'gpt' else '')
                      for number, (role, start, length, kind) in zip(numbers, extents))
    return plan


def contains_windows_boot(root):
    names = {entry.name.casefold(): entry for entry in root.iterdir()}
    boot = names.get('boot')
    return ('bootmgr' in names and boot is not None and boot.is_dir()
            and any(entry.name.casefold() == 'bcd' for entry in boot.iterdir()))


def existing_boot(disk, layout, work):
    if not layout:
        return ExistingBoot()
    efi = []
    legacy = []
    for part in layout.get('partitions', []):
        node = part['node']
        if part['type'].upper() == ESP and properties(node).get('TYPE') == 'vfat':
            with mount(node, work / 'inspect', 'ro,nodev,nosuid,noexec') as root:
                directory = root / 'EFI'
                windows = directory / 'Microsoft/Boot/bootmgfw.efi'
                if windows.is_file():
                    efi.append(ExistingBoot('uefi', 'Windows Boot Manager', identifier(node, 'UUID'),
                                            '/EFI/Microsoft/Boot/bootmgfw.efi'))
                elif directory.is_dir() and any(path.suffix.lower() == '.efi'
                                                for path in directory.rglob('*')):
                    efi.append(ExistingBoot('uefi', 'existing EFI loader'))
        if layout['label'] == 'dos' and part.get('bootable'):
            if properties(node).get('TYPE') in ('ntfs', 'vfat'):
                with mount(node, work / 'inspect', 'ro,nodev,nosuid,noexec') as root:
                    if contains_windows_boot(root):
                        legacy.append(ExistingBoot('bios', 'Windows', identifier(node, 'UUID'), '+1'))
    with open(disk, 'rb') as device:
        boot_code = device.read(440)
    if (legacy and efi) or len(legacy) > 1:
        raise InstallError('Multiple possible boot paths found. The disk needs manual bootloader setup.')
    if legacy:
        if b'GRUB' in boot_code or b'LILO' in boot_code:
            raise InstallError('An existing BIOS boot menu was detected. Its entries need manual integration.')
        return legacy[0]
    if efi:
        return next((loader for loader in efi if loader.path), efi[0])
    if any(boot_code):
        raise InstallError('An existing boot sector was found, but its bootloader could not be identified.')
    return ExistingBoot()


def check_architecture(image):
    machine = platform.machine()
    host = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(machine, machine)
    if image.arch != host:
        raise InstallError(f'The image is {image.arch}, but this live session is {host}')


def boot_target(image, mode):
    check_architecture(image)
    if mode == 'bios':
        if image.arch != 'amd64':
            raise InstallError('BuildTool ARM64 images require UEFI')
        return 'i386-pc', ''
    firmware = Path('/sys/firmware/efi')
    if not firmware.is_dir():
        raise InstallError('Boot the live media in UEFI mode to register the UEFI bootloader')
    if (firmware / 'fw_platform_size').read_text().strip() != '64':
        raise InstallError('BuildTool UEFI images require 64-bit firmware')
    require({'efibootmgr': 'efibootmgr'})
    command('efibootmgr', capture=True)
    for variable in (firmware / 'efivars').glob('SecureBoot-*'):
        state = variable.read_bytes()
        if len(state) < 5 or state[4] != 0:
            raise InstallError('Disable Secure Boot before installing this unsigned BuildTool image')
    return GRUB_TARGETS[image.arch]


def partition_command(plan, preview=False):
    args = ['sfdisk', '--lock=yes', '--wipe-partitions', 'never']
    if preview:
        args.append('--no-act')
    if plan.replace:
        args.extend(('--wipe', 'always'))
    else:
        args.extend(('--wipe', 'never', '--append'))
    return command(*args, plan.disk, input_text=plan.script(), capture=True).stdout


def confirmed_layout(plan, original):
    current = table(plan.disk)
    if not current or current['label'] != plan.scheme:
        raise InstallError('The partition table on disk differs from the installation plan')
    entries = {entry['node']: entry for entry in current['partitions']}
    expected = {partition_node(plan.disk, part.number) for part in plan.parts}
    if not plan.replace:
        if current.get('id') != original.get('id'):
            raise InstallError('The existing disk identifier changed')
        for entry in original.get('partitions', []):
            if entries.get(entry['node']) != entry:
                raise InstallError(f'Existing partition {entry["node"]} differs from the original layout')
            expected.add(entry['node'])
    if entries.keys() != expected:
        raise InstallError('The disk contains partitions outside the installation plan')
    for part in plan.parts:
        node = partition_node(plan.disk, part.number)
        entry = entries.get(node)
        if (not entry or entry['start'] != part.start or entry['size'] != part.size
                or entry['type'].lower() != part.kind.lower()
                or (part.guid and entry.get('uuid', '').lower() != part.guid)):
            raise InstallError(f'Partition {node} differs from the installation plan')
    return entries


def backup_table(disk, original, directory):
    directory = Path(tempfile.mkdtemp(prefix='libitina-disk-backup-', dir=directory))
    with open(disk, 'rb') as device:
        (directory / 'first-mib.bin').write_bytes(device.read(MIB))
    if original:
        (directory / 'partition-table.sfdisk').write_text(
            command('sfdisk', '--dump', disk, capture=True).stdout)
        command('sfdisk', '--backup-pt-sectors', '--backup-file', directory / 'sector', disk,
                capture=True)
    report(f'Partition table and initial boot sectors backed up in {directory}', flush=True)
    return directory


def remove_new_partitions(plan, original, identity):
    if disk_snapshot(plan.disk) != identity:
        raise InstallError('The target disk changed')
    confirmed_layout(plan, original)
    numbers = sorted((part.number for part in plan.parts), reverse=True)
    command('sfdisk', '--lock=yes', '--delete', plan.disk, *numbers, capture=True)
    command('udevadm', 'settle')
    if table(plan.disk) != original:
        raise InstallError('The restored partition table differs from the original layout')


def planned_id(plan, original, part):
    if plan.scheme == 'gpt':
        return part.guid
    return dos_partuuid(original, part.number)


def dos_partuuid(layout, number):
    return f'{layout["id"][2:].lower()}-{number:02x}'


def prepare_recovery(image, ids, work, partition_size):
    volume = image.volumes['recovery']
    squashfs = work / 'recovery.squashfs'
    options = 'ro,nodev,nosuid,noexec'
    if image.system_archive is not None:
        options += ',loop'
    with mount(volume.node, work / 'recovery-source', options) as source:
        unit = source / NETWORK_UNIT
        if not unit.is_file():
            return None
        config = unit.read_text()
        for role in ('system', 'home') if image.rootless else ('system',):
            former = f'/dev/disk/by-partuuid/{image.volumes[role].partuuid}'
            if former not in config:
                raise InstallError(f'RecoveryOS has an unexpected {role} partition reference')
            config = config.replace(former, f'/dev/disk/by-partuuid/{ids[role]}')
        replacement = work / unit.name
        replacement.write_text(config)
        metadata = unit.stat()
        pseudo = (f'{NETWORK_UNIT} f {stat.S_IMODE(metadata.st_mode):o} '
                  f'{metadata.st_uid} {metadata.st_gid} cat -- {shlex.quote(str(replacement))}')
        # Read the original filesystem in place so scratch space holds only the compressed result.
        command('mksquashfs', source, squashfs, '-noappend', '-no-progress', '-exit-on-error',
                '-mem', '128M', '-p', pseudo, '-e', NETWORK_UNIT)
    if squashfs.stat().st_size > partition_size:
        raise InstallError('The rebuilt RecoveryOS exceeds the image recovery partition size')
    installed = command('unsquashfs', '-cat', squashfs, NETWORK_UNIT, capture=True).stdout
    if installed != config:
        raise InstallError('Could not verify the updated network configuration in RecoveryOS')
    return squashfs


def show_recovery_space(volume, work):
    stats = command('unsquashfs', '-s', volume.node, capture=True).stdout
    size = re.search(r'^Filesystem size (\d+) bytes', stats, re.MULTILINE)
    if size:
        available = shutil.disk_usage(work).free // MIB
        report(f'RecoveryOS compressed source is {int(size[1]) / MIB:.1f} MiB. '
              f'{available} MiB free in {work.parent} for the rebuilt image.')


def verify_partition(node, partuuid, size):
    if not Path(node).is_block_device():
        raise InstallError(f'The kernel did not expose the expected partition {node}')
    actual = command('lsblk', '--nodeps', '--noheadings', '--output', 'PARTUUID',
                     node, capture=True).stdout.strip()
    if (actual.lower() != partuuid.lower()
            or int(command('blockdev', '--getsize64', node, capture=True).stdout) != size):
        raise InstallError(f'The kernel has an unexpected size or identity for {node}')


def copy_volume(source, node):
    observe = None
    if INSTALL_PROGRESS.get() is not None:
        path = Path(source)
        total = (path.stat().st_size if path.is_file() else
                 int(command('blockdev', '--getsize64', source, capture=True).stdout))

        def observe(line):
            match = re.match(r'\s*(\d+) bytes\b', line)
            if match:
                work_progress(int(match[1]) / total)

    command('dd', f'if={source}', f'of={node}', 'bs=8M', 'iflag=fullblock',
            'conv=fsync', 'status=progress', observe=observe)
    work_progress(1)


def write_volumes(plan, entries, image, ids, recovery):
    devices = {}
    fsids = {}
    parts = [part for part in plan.parts if part.role in image.volumes]
    span = (.38 if image.system_archive else .88) - .20
    for index, part in enumerate(parts):
        role = part.role
        stage(f'Installing {role}', .20 + span * index / len(parts),
              .20 + span * (index + 1) / len(parts))
        node = partition_node(plan.disk, part.number)
        verify_partition(node, ids[role], entries[node]['size'] * plan.sector)
        report(f'Installing {role} on {node}', flush=True)
        command('wipefs', '--all', '--lock=yes', node)
        if role == 'fat':
            command('mkfs.vfat', '-F', '32', '-n', 'LIBITINA', node)
        elif image.system_archive is not None and role in ('system', 'home'):
            command('mkfs.ext4', '-F', '-L', 'DEBROOT' if role == 'system' else 'DEBHOME', node)
        else:
            source = recovery if role == 'recovery' and recovery else image.volumes[role].node
            copy_volume(source, node)
            if role in ('system', 'home'):
                fsck = command('e2fsck', '-f', '-p', node, check=False)
                if fsck.returncode not in (0, 1):
                    raise InstallError(f'e2fsck could not verify {node}')
                command('tune2fs', '-U', 'random', node)
        devices[role] = node
        if role != 'recovery':
            fsids[role] = identifier(node, 'UUID')
    return devices, fsids


def set_fstab(root, image, fsids):
    entries = []
    if image.rootless:
        entries.append('/run/libitina-rootless/state/home /home none bind 0 0')
    else:
        entries.extend((f'UUID={fsids["system"]} / ext4 defaults 0 1',
                        f'UUID={fsids["home"]} /home ext4 defaults 0 2'))
    if 'fat' in fsids:
        options, fsck_pass = ('ro,umask=0077', 0) if image.rootless else ('umask=0077', 2)
        entries.append(f'UUID={fsids["fat"]} /boot/efi vfat {options} 0 {fsck_pass}')
    (root / 'etc/fstab').write_text('\n'.join(entries) + '\n')


def replace_refs(path, pairs):
    config = path.read_text()
    for previous, current in pairs:
        if not previous or previous not in config:
            raise InstallError(f'Unexpected partition reference in {path.name}')
        config = config.replace(previous, current)
    path.write_text(config)


def configure_main(root, plan, image, ids, fsids, loader, *, write_recovery_env=True):
    set_fstab(root, image, fsids)
    expand = root / 'etc/systemd/system/multi-user.target.wants/expand-home.service'
    expand.unlink(missing_ok=True)
    if image.rootless:
        old = image.volumes['home'].partuuid
        replace_refs(root / 'etc/initramfs-tools/scripts/libitina-rootless', [(old, ids['home'])])
        definition = root / 'usr/lib/libitina/repart.d/10-home.conf'
        if plan.scheme == 'gpt':
            replace_refs(definition, [(old, ids['home'])])
        else:
            definition.unlink()
    if 'recovery' in image.volumes:
        file = root / 'etc/grub.d/41_recovery'
        replace_refs(file, [(image.volumes['fat'].uuid, fsids['fat']),
                            (image.volumes['system'].uuid, fsids['system']),
                            (image.volumes['recovery'].partuuid, ids['recovery'])])
        if write_recovery_env:
            env = root / 'boot/efi' / RECOVERY_ENV
            env.parent.mkdir(parents=True, exist_ok=True)
            command('grub-editenv', env, 'create')
    overrides = root / 'etc/default/grub.d/99-bare-metal.cfg'
    overrides.write_text('GRUB_TIMEOUT_STYLE=menu\nGRUB_TIMEOUT=5\n'
                         'GRUB_DISABLE_OS_PROBER=true\n')
    if loader.path:
        entry = root / 'etc/grub.d/42_libitina_windows'
        extra = '    insmod ntfs\n' if loader.mode == 'bios' else '    insmod fat\n'
        entry.write_text("#!/bin/sh\ncat <<'GRUB_EOF'\n"
                         f"menuentry '{loader.title}' --id libitina-windows {{\n"
                         '    insmod chain\n'
                         f'{extra}'
                         f'    search --no-floppy --fs-uuid --set=root {loader.uuid}\n'
                         f'    chainloader {loader.path}\n'
                         '}\nGRUB_EOF\n')
        entry.chmod(0o755)


@contextmanager
def guest_system(root):
    with ExitStack() as stack:
        stack.enter_context(mount('/dev', root / 'dev', 'bind'))
        stack.enter_context(mount('/dev/pts', root / 'dev/pts', 'bind'))
        stack.enter_context(pseudo_mount('proc', root / 'proc'))
        stack.enter_context(pseudo_mount('sysfs', root / 'sys'))
        yield


@contextmanager
def pseudo_mount(filesystem, target):
    command('mount', '-t', filesystem, filesystem, target)
    try:
        yield
    finally:
        command('umount', target)


def register_efi(plan, esp_number, filename):
    def entries(output):
        return set(re.findall(r'^Boot([0-9A-Fa-f]{4})\*?\s', output, re.MULTILINE))

    before = command('efibootmgr', capture=True).stdout
    order = re.search(r'^BootOrder:\s*([0-9A-Fa-f,]+)', before, re.MULTILINE)
    command('efibootmgr', '--create-only', '--disk', plan.disk, '--part', esp_number,
            '--label', 'LibitinaOS', '--loader', '\\EFI\\Libitina\\' + filename)
    after = command('efibootmgr', capture=True).stdout
    new = entries(after) - entries(before)
    if len(new) != 1:
        raise InstallError('The Libitina EFI loader was installed, but its firmware entry could not be identified')
    boot_order = order.group(1).split(',') if order else []
    number = new.pop()
    boot_order = [number, *boot_order] if plan.replace else [*boot_order, number]
    command('efibootmgr', '--bootorder', ','.join(boot_order))


def build_boot_config(root, image):
    with guest_system(root):
        if image.rootless:
            command('chroot', root, 'update-initramfs', '-u', '-k', 'all')
        command('chroot', root, 'update-grub')
    command('grub-script-check', root / 'boot/grub/grub.cfg')


def install_boot(plan, root, target, filename):
    args = ['grub-install', f'--target={target}', f'--boot-directory={root / "boot"}', '--recheck']
    if filename:
        efi = root / 'boot/efi'
        ubuntu_options = ('--no-extra-removable', '--no-uefi-secure-boot')
        supported = command('grub-install', '--help', capture=True).stdout
        command(*args, f'--efi-directory={efi}', '--bootloader-id=Libitina', '--no-nvram',
                *(option for option in ubuntu_options if option in supported))
        loader = efi / 'EFI/Libitina' / filename
        fallback = efi / 'EFI/BOOT'
        fallback.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(loader, fallback / {'grubx64.efi': 'BOOTX64.EFI',
                                           'grubaa64.efi': 'BOOTAA64.EFI'}[filename])
        command('sync', '-f', efi)
        esp_number = next(part.number for part in plan.parts if part.role == 'fat')
        register_efi(plan, esp_number, filename)
    else:
        command(*args, '--disk-module=biosdisk', plan.disk)


def print_plan(plan, image, mode, loader):
    action = 'Replace all partitions' if plan.replace else 'Install into unallocated space'
    report(f'\n{action} on {plan.disk}, {plan.scheme.upper()}, {mode.upper()}.')
    report(f'Image: {image.arch}, {"rootless" if image.rootless else "writable root"}'
          + (', RecoveryOS' if 'recovery' in image.volumes else ''))
    if loader.title:
        report(f'Existing bootloader: {loader.title}')
    if not plan.replace and mode == 'bios':
        report('GRUB will replace the boot code on the disk and provide the boot menu.')
    if not plan.replace and plan.scheme == 'dos' and image.rootless:
        report('The GPT-based factory-reset command is unavailable on MBR.')
    for part in plan.parts:
        report(f'  {partition_node(plan.disk, part.number):16} {part.role:10} '
              f'{part.size * plan.sector / MIB:10.1f} MiB at sector {part.start}')


def image_source(image_path, windows_partition=''):
    image_path = image_path.strip()
    if not image_path:
        raise InstallError('Enter a path to the BuildTool IMG')
    if windows_partition:
        path = Path(image_path)
        if path.is_absolute() or '..' in path.parts:
            raise InstallError('Use an image path relative to the Windows partition root')
        return ImageSource(path, str(Path(windows_partition).resolve(strict=True)))
    if image_path.startswith('~/') and os.environ.get('SUDO_USER'):
        image_path = str(Path(pwd.getpwnam(os.environ['SUDO_USER']).pw_dir) / image_path[2:])
    return ImageSource(Path(image_path).expanduser().resolve(strict=True))


def run_install(source, disk, mode, *, work_dir, backup_dir, confirm, output=None,
                expected_identity=None, progress=None):
    """Prepare and review a plan under the disk lock before applying it."""
    booted_recovery = None
    if mode == 'ota':
        disk, booted_recovery = ota_boot_disk()
    disk = str(Path(disk).resolve(strict=True))
    identity = disk_snapshot(disk, booted_recovery=booted_recovery)
    if expected_identity is not None and identity != expected_identity:
        raise InstallError('The target disk changed after it was selected. Refresh the disk list.')
    token = INSTALL_OUTPUT.set(output)
    progress_token = INSTALL_PROGRESS.set(progress)
    try:
        with lock_disk(identity), tempfile.TemporaryDirectory(
                prefix='libitina-install-', dir=work_dir) as directory:
            if mode == 'ota':
                update_disk(None, disk, identity, Path(directory), None,
                            booted_recovery=booted_recovery)
            elif mode == 'update':
                update_disk(source, disk, identity, Path(directory), confirm, backup_dir=backup_dir)
            else:
                install_to_disk(source, disk, identity, mode, Path(directory), backup_dir, confirm)
    finally:
        INSTALL_OUTPUT.reset(token)
        INSTALL_PROGRESS.reset(progress_token)


def check_windows_source(source, original, replace):
    partition = source.windows_partition
    if not partition:
        return
    if replace:
        raise InstallError('A Windows partition on the target disk is only supported in free-space mode')
    entries = (original or {}).get('partitions', [])
    if not any(entry['node'] == partition for entry in entries):
        raise InstallError('The Windows source must be an existing partition on the selected disk')
    require({'ntfs-3g': 'ntfs-3g'})
    if properties(partition).get('TYPE') != 'ntfs':
        raise InstallError('The Windows source partition must contain an NTFS filesystem')


def install_to_disk(source, disk, identity, action, work, backup_dir, confirm):
    if action not in ('f', 'r', 'free', 'replace'):
        raise InstallError('Choose free space or replace disk')
    replace = action in ('r', 'replace')
    original = table(disk)
    check_windows_source(source, original, replace)
    loader = ExistingBoot() if replace else existing_boot(disk, original, work)
    mode = loader.mode or ('uefi' if Path('/sys/firmware/efi').is_dir() else 'bios')
    sector = int(command('blockdev', '--getss', disk, capture=True).stdout)
    if mode == 'bios' and sector != 512:
        raise InstallError('Legacy BIOS installation requires a disk with 512-byte logical sectors')
    if mode == 'bios' and not replace and original and original['label'] == 'dos':
        first = min((entry['start'] for entry in original.get('partitions', [])),
                    default=MIB // sector)
        if first * sector < 1000 * 1024:
            raise InstallError('The MBR gap is too small to embed BIOS GRUB safely')
    with source.open(work) as (image, fingerprint):
        target, filename = boot_target(image, mode)
        modules = Path('/usr/lib/grub') / target / 'modinfo.sh'
        if not modules.is_file():
            package = 'grub-pc-bin' if target == 'i386-pc' else f'grub-efi-{image.arch}-bin'
            raise InstallError(f'Install the GRUB target with sudo apt install {package}')
        plan = partition_plan(disk, identity[1], sector, original, replace, mode, image)
        print_plan(plan, image, mode, loader)
        if source.windows_partition:
            report(f'Windows image source: {source.windows_partition}, mounted read-only for image reads.')
        if 'recovery' in image.volumes:
            require({'unsquashfs': 'squashfs-tools', 'mksquashfs': 'squashfs-tools'})
            show_recovery_space(image.volumes['recovery'], work)
    if disk_snapshot(disk) != identity or table(disk) != original:
        raise InstallError('The target disk or its partition table changed while inspecting the image')
    partition_command(plan, preview=True)
    if confirm is None:
        return
    if not confirm(plan):
        raise InstallCancelled('Installation cancelled')
    stage(*INSTALL_PREPARE)
    ids = {part.role: planned_id(plan, original, part) for part in plan.parts
           if part.role in image.volumes}
    recovery = None
    if 'recovery' in image.volumes:
        length = next(part.size for part in plan.parts if part.role == 'recovery') * sector
        with source.open(work, fingerprint) as (current_image, _):
            recovery = prepare_recovery(current_image, ids, work, length)
    if disk_snapshot(disk) != identity or table(disk) != original:
        raise InstallError('The target disk or its partition table changed after confirmation')
    stage(*INSTALL_PARTITION)
    backup = backup_table(disk, original, backup_dir)
    can_remove = False
    try:
        partition_command(plan)
        command('udevadm', 'settle')
        entries = confirmed_layout(plan, original)
        if disk_snapshot(disk) != identity:
            raise InstallError('The target disk changed after partitioning')
        can_remove = not replace
        with source.open(work, fingerprint) as (current_image, _), ExitStack() as stack:
            devices, fsids = write_volumes(plan, entries, current_image, ids, recovery)
            root = stack.enter_context(mount(devices['system'], work / 'installed'))
            if not image.rootless:
                stack.enter_context(mount(devices['home'], root / 'home'))
            if current_image.system_archive is not None:
                stage(*INSTALL_EXTRACT)
                extract_system(current_image.system_archive, root)
            if 'fat' in devices:
                stack.enter_context(mount(devices['fat'], root / 'boot/efi'))
            stage(*INSTALL_BOOT)
            configure_main(root, plan, image, ids, fsids, loader)
            build_boot_config(root, image)
            can_remove = False
            install_boot(plan, root, target, filename)
            stage(*INSTALL_VERIFY)
            command('sync')
        confirmed_layout(plan, original)
    except (InstallError, OSError, ValueError, KeyError, KeyboardInterrupt):
        if can_remove:
            try:
                remove_new_partitions(plan, original, identity)
            except (InstallError, OSError, ValueError, KeyError) as error:
                report(f'Could not restore the original layout. {error}', error=True)
            else:
                report('Removed the new partitions and verified the original layout.', error=True)
                raise
        report(f'The disk may contain a partial installation. Partition backups are in {backup}.',
              error=True)
        raise
    report(f'LibitinaOS installed on {disk}. Reboot and select it in the boot menu.')


@dataclass(frozen=True)
class UpdateTarget:
    system: Volume
    home: Volume
    recovery: Volume | None
    fat: Volume | None


def detect_update_target(original, work, *, booted_recovery=None):
    entries = (original or {}).get('partitions', [])
    sector = (original or {}).get('sectorsize', 512)
    volumes = {}
    probes = {}
    for entry in entries:
        node = entry['node']
        probe = properties(node)
        probes[node] = probe
        partuuid = probe.get('PART_ENTRY_UUID') or entry.get('uuid')
        if not partuuid and original['label'] == 'dos':
            partuuid = dos_partuuid(original, number_of(node))
        if partuuid:
            volumes[partuuid.lower()] = Volume('', node, entry['size'] * sector,
                                                probe.get('UUID', ''), partuuid.lower())
    recovery_id = next((key for key, volume in volumes.items()
                        if volume.node == booted_recovery), None)
    matches = []
    for system in volumes.values():
        probe = probes[system.node]
        if probe.get('LABEL') != 'DEBROOT' or probe.get('TYPE') != 'ext4':
            continue
        with mount(system.node, work / 'inspect-update', 'ro,noload,nodev,nosuid,noexec') as root:
            metadata = root / 'etc/libitina-info'
            hook = root / 'etc/initramfs-tools/scripts/libitina-rootless'
            if not metadata.is_file() or not hook.is_file():
                continue
            info = json.loads(metadata.read_text())
            if info.get('is_rootless') is not True:
                continue
            menu = root / 'etc/grub.d/41_recovery'
            ref = (re.search(r'root=PARTUUID=([0-9a-fA-F-]+)', menu.read_text())
                   if menu.is_file() else None)
            if booted_recovery and (not ref or ref[1].lower() != recovery_id):
                continue
            home_ref = re.search(r"local_device_setup 'PARTUUID=([0-9a-fA-F-]+)'", hook.read_text())
            home = volumes.get(home_ref[1].lower()) if home_ref else None
            if home is None or home == system or probes[home.node].get('TYPE') != 'ext4':
                raise InstallError('The rootless installation does not reference a home partition on this disk')
            recovery = None
            if info.get('has_recovery') or menu.is_file():
                recovery = volumes.get(ref[1].lower()) if ref else None
                if recovery is None or probes[recovery.node].get('TYPE') != 'squashfs':
                    raise InstallError('The installed RecoveryOS partition could not be verified')
            fat = None
            for line in (root / 'etc/fstab').read_text().splitlines():
                fields = line.split()
                if len(fields) < 2 or fields[1] != '/boot/efi':
                    continue
                key, _, value = fields[0].partition('=')
                candidates = [v for v in volumes.values() if probes[v.node].get('TYPE') == 'vfat'
                              and {'UUID': v.uuid, 'PARTUUID': v.partuuid,
                                   'LABEL': probes[v.node].get('LABEL')}.get(key) == value]
                if len(candidates) != 1:
                    raise InstallError('The installed boot partition could not be verified')
                fat = candidates[0]
                break
            if recovery and fat is None:
                raise InstallError('The installed RecoveryOS boot environment could not be verified')
            matches.append((UpdateTarget(system, home, recovery, fat), info.get('target_architecture')))
    if len(matches) != 1:
        raise InstallError('Select a disk containing exactly one detectable rootless LibitinaOS installation')
    return matches[0]


def update_plan(disk, original, target):
    plan = Plan(disk, original['sectorsize'], original['label'], False, update=True)
    entries = {entry['node']: entry for entry in original['partitions']}
    for role, volume in (('system', target.system), ('recovery', target.recovery)):
        if volume is not None:
            entry = entries[volume.node]
            plan.parts.append(Allocation(role, number_of(volume.node), entry['start'],
                                         entry['size'], entry['type'], volume.partuuid))
    return plan


RECOVERY_BOOT_FILES = ('boot/recovery/vmlinuz', 'boot/recovery/initrd.img',
                       'etc/grub.d/41_recovery', 'usr/local/bin/libitina-recovery')


def save_existing_boot(target, work, *, preserve_recovery=False):
    saved = work / 'previous-boot'
    saved.mkdir()
    with mount(target.system.node, work / 'inspect-update', 'ro,noload,nodev,nosuid,noexec') as root:
        paths = ['boot/grub', 'etc/grub.d/42_libitina_windows']
        if preserve_recovery:
            if not all((root / path).is_file() for path in RECOVERY_BOOT_FILES):
                raise InstallError('Could not find the installed RecoveryOS boot files')
            paths.extend(RECOVERY_BOOT_FILES)
        for relative in paths:
            path = root / relative
            if path.exists():
                destination = saved / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                command('cp', '-a', path, destination)
    return saved


# Only persistent machine and login configuration carries forward to the new base.
UPGRADE_OVERLAY_PATHS = (
    'etc/passwd', 'etc/shadow', 'etc/group', 'etc/gshadow', 'etc/subuid', 'etc/subgid',
    'etc/sudoers',
    'etc/hostname', 'etc/hosts', 'etc/machine-id', 'etc/machine-info', 'var/lib/dbus/machine-id',
    'etc/localtime', 'etc/timezone', 'etc/locale.gen', 'etc/locale.conf',
    'etc/default/locale', 'etc/default/keyboard', 'etc/X11/xorg.conf.d/00-keyboard.conf',
    'etc/NetworkManager/NetworkManager.conf', 'var/lib/NetworkManager/secret_key',
    'etc/lightdm/lightdm.conf', 'etc/lightdm/lightdm-gtk-greeter.conf',
    'var/lib/libitina/setup-complete', 'var/lib/libitina/setup-user',
    'var/lib/libitina-setup-in-progress',
)
UPGRADE_OVERLAY_DIRECTORIES = (
    'etc/sudoers.d', 'etc/NetworkManager/conf.d', 'etc/NetworkManager/system-connections',
    'etc/NetworkManager/certs', 'etc/lightdm/lightdm.conf.d', 'var/cache/lightdm/dmrc',
    'var/lib/AccountsService/users', 'var/lib/AccountsService/icons', 'var/lib/libitina/oobe-recovery',
)
OOBE_PATHS = (
    'etc/lightdm/lightdm.conf.d/90-libitina-oobe.conf',
    'etc/sudoers.d/libitina-oobe',
    'usr/share/wayland-sessions/libitina-oobe.desktop',
)


def overlay_entry(root, relative):
    """Lstat an entry without following symlinks in its parent path."""
    try:
        for parent in reversed(relative.parents):
            if parent != Path('.') and not stat.S_ISDIR((root / parent).lstat().st_mode):
                return None
        return (root / relative).lstat()
    except FileNotFoundError:
        return None


def make_overlay_parents(destination, relative, previous):
    for parent in reversed(relative.parents):
        folder = destination / parent
        entry = overlay_entry(destination, parent)
        if entry:
            if not stat.S_ISDIR(entry.st_mode):
                raise InstallError(f'Unexpected non-directory in staged overlay: {parent}')
            continue
        info = overlay_entry(previous, parent)
        folder.mkdir()
        if info and stat.S_ISDIR(info.st_mode):
            os.chown(folder, info.st_uid, info.st_gid)
            folder.chmod(stat.S_IMODE(info.st_mode))


def copy_overlay_entry(upper, previous, destination, relative):
    original = overlay_entry(upper, relative)
    if original is None:
        return
    visible = overlay_entry(previous, relative)
    if visible is None:
        return
    if stat.S_ISDIR(original.st_mode) and stat.S_ISDIR(visible.st_mode):
        for child in (upper / relative).iterdir():
            copy_overlay_entry(upper, previous, destination, relative / child.name)
    elif stat.S_ISREG(visible.st_mode) or stat.S_ISLNK(visible.st_mode):
        make_overlay_parents(destination, relative, previous)
        command('cp', '-a', '--', previous / relative, destination / relative)


def copy_upgrade_overlay(upper, previous, destination):
    for name in UPGRADE_OVERLAY_PATHS:
        copy_overlay_entry(upper, previous, destination, Path(name))
    for name in UPGRADE_OVERLAY_DIRECTORIES:
        relative = Path(name)
        entry = overlay_entry(previous, relative)
        if entry and stat.S_ISDIR(entry.st_mode):
            copy_overlay_entry(upper, previous, destination, relative)
    ssh = Path('etc/ssh')
    ssh_dir = overlay_entry(upper, ssh)
    if ssh_dir and stat.S_ISDIR(ssh_dir.st_mode):
        for key in (upper / ssh).glob('ssh_host_*_key*'):
            if key.name.endswith(('_key', '_key.pub')):
                copy_overlay_entry(upper, previous, destination, ssh / key.name)

    marker = overlay_entry(previous, Path('var/lib/libitina/setup-complete'))
    if marker and stat.S_ISREG(marker.st_mode):
        completed = Path('var/lib/libitina/setup-complete')
        if not (destination / completed).exists():
            make_overlay_parents(destination, completed, previous)
            command('cp', '-a', '--', previous / completed, destination / completed)
        # The new base includes Belle's first-boot files. Mask them again after completed setup.
        for name in OOBE_PATHS:
            relative = Path(name)
            make_overlay_parents(destination, relative, previous)
            hidden = destination / relative
            hidden.unlink(missing_ok=True)
            os.mknod(hidden, stat.S_IFCHR, os.makedev(0, 0))


@contextmanager
def stage_upgrade_overlay(target, work):
    verify_partition(target.home.node, target.home.partuuid, target.home.size)
    with mount(target.home.node, work / 'upgrade-state', 'nodev,nosuid,noexec') as state:
        upper = state / 'upper'
        for name in ('upper', 'work'):
            entry = overlay_entry(state, Path(name))
            if entry and not stat.S_ISDIR(entry.st_mode):
                raise InstallError(f'Unexpected {name} entry on the rootless state partition')
        if not upper.exists():
            yield None
            return
        with tempfile.TemporaryDirectory(prefix='.wise-overlay-', dir=state) as directory:
            staged = Path(directory)
            (staged / 'upper').mkdir()
            (staged / 'work').mkdir()
            with mount(target.system.node, work / 'upgrade-base', 'ro,noload,nodev,nosuid,noexec') as base:
                with mount('overlay', work / 'upgrade-previous',
                           f'ro,nodev,nosuid,noexec,lowerdir={upper}:{base}',
                           filesystem='overlay') as previous:
                    copy_upgrade_overlay(upper, previous, staged / 'upper')
            yield state, staged


def exchange_directories(first, second):
    # Atomically replace an active directory on ext4, without a moment when it is missing.
    libc = ctypes.CDLL(None, use_errno=True)
    rename_exchange = libc.renameat2
    rename_exchange.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                                ctypes.c_char_p, ctypes.c_uint)
    at_fdcwd, exchange = -100, 2
    if rename_exchange(at_fdcwd, os.fsencode(first), at_fdcwd, os.fsencode(second), exchange):
        error = ctypes.get_errno()
        raise InstallError(f'Could not switch rootless overlay directories: {os.strerror(error)}')


def activate_upgrade_overlay(state, staged):
    report('Resetting the system overlay and keeping whitelisted settings…', flush=True)
    if (state / 'work').exists():
        exchange_directories(state / 'work', staged / 'work')
    else:
        (staged / 'work').rename(state / 'work')
    # Commit the fresh work directory before switching the active upper directory.
    command('sync', '-f', state)
    exchange_directories(state / 'upper', staged / 'upper')


def rebuild_upgrade_locales(root, work, overlay):
    if overlay is None:
        return
    _, staged = overlay
    upper = staged / 'upper'
    locale = overlay_entry(upper, Path('etc/locale.gen'))
    if locale is None or not stat.S_ISREG(locale.st_mode):
        return
    options = f'lowerdir={root},upperdir={upper},workdir={staged / "work"}'
    with mount('overlay', work / 'upgrade-locales', options, filesystem='overlay') as merged, \
            guest_system(merged):
        command('chroot', merged, '/usr/sbin/locale-gen')


def plan_home_growth(layout, disk_size, home_node):
    """Return size-only edits in the order required for the existing partition table."""
    sector = layout['sectorsize']
    scheme = layout['label']
    entries = layout['partitions']
    home = next(part for part in entries if part['node'] == home_node)
    home_end = home['start'] + home['size']
    edits = []
    limit = disk_size // sector
    if scheme == 'gpt':
        limit = min(limit, layout.get('lastlba', limit - MIB // sector - 1) + 1)
        neighbors = entries
    elif scheme == 'dos':
        limit = min(limit, 2**32)
        neighbors = [part for part in entries if number_of(part['node']) <= 4]
        if number_of(home_node) > 4:
            container = next((part for part in neighbors if part['type'].lower() in EXTENDED
                              and part['start'] < home['start']
                              and home_end <= part['start'] + part['size']), None)
            # A later logical partition may have an EBR before its data start.
            if container is None or any(number_of(part['node']) > 4 and part['start'] >= home_end
                                        for part in entries):
                return []
            end = container['start'] + container['size']
            limit = min([limit] + [part['start'] for part in neighbors if part['start'] >= end])
            if limit > end:
                edits.append((container['node'], limit - container['start']))
    else:
        return []
    limit = min([limit] + [part['start'] for part in neighbors if part['start'] >= home_end])
    if (limit - home_end) * sector < MIB:
        return []
    edits.append((home_node, limit - home['start']))
    return edits


def home_filesystem_size(node):
    output = command('dumpe2fs', '-h', node, capture=True).stdout
    fields = dict(line.split(':', 1) for line in output.splitlines() if ':' in line)
    return int(fields['Block count']) * int(fields['Block size'])


def grow_update_home(disk, original, identity, home, edits, backup_dir):
    verify_partition(home.node, home.partuuid, home.size)
    expected = original
    if edits:
        backup_table(disk, original, backup_dir)
    for node, size in edits:
        if disk_snapshot(disk) != identity or table(disk) != expected:
            raise InstallError('The target disk changed before expanding the home partition')
        command('sfdisk', '--lock=yes', '--wipe', 'never', '--wipe-partitions', 'never',
                '--partno', number_of(node), disk, input_text=f'size={size}\n', capture=True)
        command('udevadm', 'settle')
        expected = {**expected, 'partitions': [
            {**part, 'size': size} if part['node'] == node else part
            for part in expected['partitions']
        ]}
        if table(disk) != expected:
            raise InstallError('The disk layout differs from the planned home expansion')
    if edits:
        home = replace(home, size=edits[-1][1] * original['sectorsize'])
        verify_partition(home.node, home.partuuid, home.size)
    if home.size - home_filesystem_size(home.node) >= MIB:
        report(f'Expanding the home filesystem on {home.node}…', flush=True)
        if command('e2fsck', '-f', '-p', home.node, check=False).returncode not in (0, 1):
            raise InstallError(f'e2fsck could not verify {home.node}')
        command('resize2fs', home.node)
    return home


def update_disk(source, disk, identity, work, confirm, *, backup_dir=Path('/var/tmp'),
                booted_recovery=None):
    original = table(disk)
    ota = booted_recovery is not None
    snapshot_options = {'booted_recovery': booted_recovery} if ota else {}
    if not ota:
        check_windows_source(source, original, False)
    target, arch = detect_update_target(original, work, **snapshot_options)
    plan = update_plan(disk, original, target)
    if ota:
        if target.recovery is None or target.recovery.node != booted_recovery:
            raise InstallError('The installed rootless system does not reference the booted RecoveryOS')
        plan.parts = [part for part in plan.parts if part.role == 'system']
        growth, filesystem_size = [], target.home.size
        require({'tar': 'tar', 'gzip': 'gzip'})
        bundle = open_ota_bundle(target.home, work)
    else:
        growth = plan_home_growth(original, identity[1], target.home.node)
        require({'resize2fs': 'e2fsprogs', 'dumpe2fs': 'e2fsprogs'})
        filesystem_size = home_filesystem_size(target.home.node)
        bundle = source.open(work)
    ids = {'system': target.system.partuuid, 'home': target.home.partuuid}
    fsids = {'system': target.system.uuid}
    if target.fat:
        fsids['fat'] = target.fat.uuid
    if target.recovery:
        ids['recovery'] = target.recovery.partuuid
    with bundle as (image, fingerprint):
        check_architecture(image)
        if not image.rootless or image.arch != arch:
            raise InstallError('An update requires a rootless image for the installed architecture')
        if bool(target.recovery) != ('recovery' in image.volumes):
            raise InstallError('The update source and target must have the same RecoveryOS layout')
        if image.volumes['system'].size > target.system.size:
            raise InstallError('The update system image exceeds the existing system partition')
        if target.recovery and not ota:
            require({'unsquashfs': 'squashfs-tools', 'mksquashfs': 'squashfs-tools'})
            show_recovery_space(image.volumes['recovery'], work)
        report(f'Update the rootless installation on {disk}.')
        for part in plan.parts:
            report(f'  {partition_node(disk, part.number)}  {part.role}')
        report(f'Keep personal files on {target.home.node} and keep the bootloader.')
        if growth:
            size = growth[-1][1] * plan.sector
            report(f'Grow {target.home.node} from {target.home.size / 1024**3:.2f} '
                   f'to {size / 1024**3:.2f} GiB using adjacent free space.')
        elif target.home.size - filesystem_size >= MIB:
            report(f'Expand the filesystem on {target.home.node} to fill its partition.')
        report('Reset the system overlay, keeping accounts, setup state, and whitelisted settings.')
    if disk_snapshot(disk, **snapshot_options) != identity or table(disk) != original:
        raise InstallError('The target disk or its partition table changed while preparing the update')
    if not ota:
        if confirm is None:
            return
        if not confirm(plan):
            raise InstallCancelled('Update cancelled')
    stage(*UPDATE_PREPARE)
    if disk_snapshot(disk, **snapshot_options) != identity or table(disk) != original:
        raise InstallError('The target disk or its partition table changed after confirmation')
    if detect_update_target(original, work, **snapshot_options) != (target, arch):
        raise InstallError('The installed rootless layout changed after confirmation')
    saved = save_existing_boot(target, work, preserve_recovery=ota)
    recovery = None
    if target.recovery and not ota:
        with source.open(work, fingerprint) as (current, _):
            recovery = prepare_recovery(current, ids, work, target.recovery.size)
            if recovery is None and current.volumes['recovery'].size > target.recovery.size:
                raise InstallError('The update RecoveryOS exceeds the existing recovery partition')
    if disk_snapshot(disk, **snapshot_options) != identity or table(disk) != original:
        raise InstallError('The target disk or its partition table changed before the update')
    changed = False
    try:
        if growth or target.home.size - filesystem_size >= MIB:
            changed = True
            stage(*UPDATE_HOME)
            home = grow_update_home(disk, original, identity, target.home, growth, backup_dir)
            target = replace(target, home=home)
        stage(*UPDATE_SAVE)
        with stage_upgrade_overlay(target, work) as overlay:
            bundle = (open_ota_bundle(target.home, work, fingerprint, home_root=work / 'upgrade-state')
                      if ota else source.open(work, fingerprint))
            with bundle as (current, _):
                node = target.system.node
                verify_partition(node, target.system.partuuid, target.system.size)
                changed = True
                stage(*UPDATE_SYSTEM)
                report(f'Updating the system on {node}', flush=True)
                if current.system_archive is None:
                    copy_volume(current.volumes['system'].node, node)
                    fsck = command('e2fsck', '-f', '-p', node, check=False)
                    if fsck.returncode not in (0, 1):
                        raise InstallError(f'e2fsck could not verify {node}')
                    command('tune2fs', '-U', target.system.uuid, node)
                    command('resize2fs', node)
                else:
                    command('mkfs.ext4', '-F', '-L', 'DEBROOT', '-U', target.system.uuid, node)
                    with mount(node, work / 'updated-system') as root:
                        extract_system(current.system_archive, root)
            with mount(node, work / 'updated-system') as root:
                stage(*UPDATE_CONFIGURE)
                configure_main(root, plan, image, ids, fsids, ExistingBoot(), write_recovery_env=False)
                if (saved / 'boot/grub').is_dir():
                    command('cp', '-a', f'{saved / "boot/grub"}/.', root / 'boot/grub')
                if ota:
                    for relative in RECOVERY_BOOT_FILES:
                        command('cp', '-a', saved / relative, root / relative)
                windows_entry = saved / 'etc/grub.d/42_libitina_windows'
                if windows_entry.is_file():
                    command('cp', '-a', windows_entry, root / 'etc/grub.d')
                build_boot_config(root, image)
                rebuild_upgrade_locales(root, work, overlay)
            if target.recovery and not ota:
                with source.open(work, fingerprint) as (current, _):
                    verify_partition(target.recovery.node, target.recovery.partuuid, target.recovery.size)
                    stage(*UPDATE_RECOVERY)
                    report(f'Updating RecoveryOS on {target.recovery.node}', flush=True)
                    copy_volume(recovery or current.volumes['recovery'].node, target.recovery.node)
            stage(*UPDATE_FINISH)
            if overlay is not None:
                activate_upgrade_overlay(*overlay)
        command('sync')
    except (InstallError, OSError, ValueError, KeyError, KeyboardInterrupt):
        if changed:
            report('The update stopped after writing began. The system may need repair from Wise media.',
                   error=True)
        raise
    report(f'LibitinaOS updated on {disk}. Personal files in /home were preserved.')


def confirmation_action(plan):
    return 'UPDATE' if plan.update else 'REPLACE' if plan.replace else 'INSTALL'


def confirm_terminal(plan):
    confirmation = f'{confirmation_action(plan)} {plan.disk}'
    return input(f'Enter {confirmation} to continue: ').strip() == confirmation


def enter_mount_namespace(script):
    os.execvp('unshare', ['unshare', '--mount', '--propagation', 'private',
                         sys.executable, str(Path(script).resolve()),
                         *sys.argv[1:], '--mount-namespace'])


def require_install_tools():
    require({'unshare': 'util-linux', 'lsblk': 'util-linux', 'blkid': 'util-linux',
             'blockdev': 'util-linux', 'sfdisk': 'fdisk', 'losetup': 'mount',
             'wipefs': 'util-linux', 'mount': 'mount', 'udevadm': 'udev',
             'mkfs.vfat': 'dosfstools', 'tune2fs': 'e2fsprogs', 'e2fsck': 'e2fsprogs',
             'grub-install': 'grub2-common', 'grub-script-check': 'grub-common',
             'grub-editenv': 'grub-common'})


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=('Run as root. Free-space mode uses contiguous unallocated space and keeps '
                'existing partitions. Use a persistent external directory for --backup-dir '
                'if you need the backups after leaving the live session.'))
    parser.add_argument('--image', help='BuildTool IMG or Wise bundle manifest/system.tar.gz, relative to the partition '
                        'root when using --windows-source')
    parser.add_argument('--windows-source', metavar='PARTITION',
                        help='read the IMG from an existing NTFS partition on the target disk')
    parser.add_argument('--disk', help='whole target disk, such as /dev/sda')
    parser.add_argument('--mode', choices=('free', 'replace', 'update'), help='installation or rootless update mode')
    parser.add_argument('--dry-run', action='store_true', help='inspect the image and preview the disk plan')
    parser.add_argument('--work-dir', type=Path, default=Path('/var/tmp'),
                        help='scratch space for the compressed RecoveryOS rebuild, default /var/tmp')
    parser.add_argument('--backup-dir', type=Path, default=Path('/var/tmp'),
                        help='parent directory for partition table backups, default /var/tmp')
    parser.add_argument('--mount-namespace', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.exit(1, 'Run this installer as root from a live session.\n')
    try:
        require_install_tools()
        if not args.mount_namespace:
            enter_mount_namespace(__file__)
        prompt = ('Path to the image or bundle relative to the Windows partition root: '
                  if args.windows_source else 'Path to the trusted BuildTool IMG or Wise bundle: ')
        detected = bundled_image() if not args.image and not args.windows_source else None
        source = image_source(args.image or (str(detected) if detected else input(prompt)),
                              args.windows_source)
        disk = args.disk or choose_disk()
        mode = args.mode or ('free' if source.windows_partition else
                             input('Choose free space [f], replace disk [r], or update: ').strip().lower())
        run_install(source, disk, mode, work_dir=args.work_dir, backup_dir=args.backup_dir,
                    confirm=None if args.dry_run else confirm_terminal)
    except (InstallError, OSError, ValueError, KeyError, EOFError, KeyboardInterrupt) as error:
        parser.exit(1, f'Installer stopped. {error or "Installation cancelled."}\n')


if __name__ == '__main__':
    main()
