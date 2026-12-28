#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage a trusted Wise bundle and reboot into RecoveryOS for an OTA update."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from zipfile import BadZipFile

from download_bundle import artifact_request, bundle_name, bundle_stream, fetch, fetch_artifact, validate_url
from download_iso import log


STATE = Path('/run/libitina-rootless/state')
RECOVERY = Path('/usr/local/bin/libitina-recovery')
BUNDLE_FILES = {'libitina-info', 'system.tar.gz', 'recovery.tar.gz'}


def installed_system():
    info = json.loads(Path('/etc/libitina-info').read_text())
    if info.get('is_rootless') is not True or info.get('has_recovery') is not True:
        raise RuntimeError('OTA requires a rootless LibitinaOS installation with RecoveryOS.')
    if info.get('target_architecture') not in ('amd64', 'arm64') or not RECOVERY.is_file():
        raise RuntimeError('Could not identify an OTA-capable LibitinaOS installation.')
    return info


def select_source(info):
    print('LibitinaOS OTA update\n')
    print('1. Download a GitHub Actions bundle matching this installation')
    print('2. Download a bundle from a manual HTTPS URL')
    print('3. Cancel')
    while True:
        choice = input('Select a source [1–3]: ').strip()
        if choice == '1':
            release = platform.freedesktop_os_release().get('VERSION_CODENAME')
            if release not in ('trixie', 'forky'):
                raise RuntimeError('Could not match the installed Debian release to a GitHub Actions bundle.')
            name = bundle_name(release, info['target_architecture'],
                               rootless=True, debug=info.get('is_debug') is True)
            return artifact_request(name)
        if choice == '2':
            url = input('Trusted bundle URL: ').strip()
            validate_url(url)
            return {'url': url}
        if choice in ('3', ''):
            return None


def extract_bundle(download, name, destination):
    seen = set()
    with bundle_stream(download, name) as stream, tarfile.open(fileobj=stream, mode='r|gz') as archive:
        for member in archive:
            if member.name in ('.', './') and member.isdir():
                continue
            filename = member.name.removeprefix('./')
            if filename not in BUNDLE_FILES or filename in seen or not member.isfile():
                raise RuntimeError('The archive must contain only the three regular Wise bundle files.')
            if filename == 'libitina-info' and member.size > 1024**2:
                raise RuntimeError('The Wise bundle manifest is too large.')
            with archive.extractfile(member) as source, (destination / filename).open('xb') as output:
                shutil.copyfileobj(source, output, length=1024**2)
            seen.add(filename)
    if seen != BUNDLE_FILES:
        raise RuntimeError('The archive is missing one or more required Wise bundle files.')


def verify_bundle(directory, installed):
    metadata = json.loads((directory / 'libitina-info').read_text())
    bundle = metadata.get('wise_bundle', {})
    if bundle.get('version') != 1:
        raise RuntimeError('The archive is missing a supported Wise bundle manifest.')
    if (metadata.get('target_architecture') != installed['target_architecture']
            or metadata.get('is_rootless') is not True or metadata.get('has_recovery') is not True):
        raise RuntimeError('The bundle must include RecoveryOS and match the installed rootless architecture.')
    for filename in sorted(BUNDLE_FILES - {'libitina-info'}):
        log(f'Verifying {filename}…')
        with (directory / filename).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != bundle['sha256'][filename]:
                raise RuntimeError(f'{filename} failed the Wise bundle checksum.')


def install(request):
    if os.geteuid() != 0:
        raise RuntimeError('Polkit authorization is required.')
    info = installed_system()
    if not os.path.ismount(STATE):
        raise RuntimeError('The rootless home partition is not mounted.')
    with Path('/run/lock/libitina-ota-stage.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('Another OTA update is already being staged.') from error
        destination = STATE / 'ota'
        if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
            raise RuntimeError(f'Expected a regular directory at {destination}.')
        with tempfile.TemporaryDirectory(prefix='.ota-stage-', dir=STATE) as temporary:
            work = Path(temporary)
            downloaded = work / 'bundle.download'
            name = request.get('name')
            if name:
                fetch_artifact(request, downloaded)
            else:
                fetch(request['url'], downloaded)
            staged = work / 'bundle'
            staged.mkdir()
            log('Extracting the Wise bundle…')
            extract_bundle(downloaded, name, staged)
            verify_bundle(staged, info)
            previous = work / 'previous'
            if destination.exists():
                destination.rename(previous)
            try:
                staged.rename(destination)
            except OSError:
                if previous.exists():
                    previous.rename(destination)
                raise
        subprocess.run(['sync', '-f', str(STATE)], check=True)
        log('Bundle staged. Rebooting into RecoveryOS for the OTA update…')
        subprocess.run([str(RECOVERY), 'ota'], check=True)


def main():
    if sys.argv[1:] in (['-h'], ['--help']):
        print(__doc__)
        return
    try:
        if sys.argv[1:] == ['--authorized']:
            install(json.load(sys.stdin))
            return
        if sys.argv[1:]:
            raise RuntimeError(f'Usage: {Path(sys.argv[0]).name}')
        info = installed_system()
        request = select_source(info)
        if request is None:
            return
        print('Continue to authenticate, download the bundle, and reboot automatically.')
        if input('Stage and install this trusted update? [y/N] ').strip().lower() != 'y':
            return
        if os.geteuid() == 0:
            install(request)
        else:
            command = ['pkexec', sys.executable, str(Path(__file__).resolve()), '--authorized']
            environment = os.environ.copy()
            environment.pop('GH_AUTH', None)
            status = subprocess.run(command, input=json.dumps(request), text=True,
                                    env=environment).returncode
            if status == 126:
                sys.exit('Polkit authentication was cancelled.')
            if status == 127:
                sys.exit('Polkit could not authorize or launch the OTA utility.')
            sys.exit(status)
    except subprocess.CalledProcessError as error:
        if error.cmd[0] == 'gh':
            sys.exit('GitHub CLI request failed. Check your login with gh auth status.')
        if error.cmd[0] == 'curl':
            sys.exit(f'GitHub artifact request failed.\n{(error.stderr or "").strip()}')
        sys.exit(f'{Path(error.cmd[0]).name} failed with status {error.returncode}.')
    except (BadZipFile, tarfile.TarError, OSError, RuntimeError, ValueError, TypeError, KeyError) as error:
        sys.exit(str(error))
    except (EOFError, KeyboardInterrupt):
        sys.exit('\nOTA staging cancelled.')


if __name__ == '__main__':
    main()
