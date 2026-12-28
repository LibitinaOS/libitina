#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Download a Wise bundle tarball from GitHub Actions to your home directory."""

import argparse
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile, is_zipfile

from download_iso import latest_artifact, log, matches_artifact, signed_url


def bundle_name(release, arch, *, rootless, debug):
    suffix = ('-rootless' if rootless else '') + ('-debug' if debug else '')
    return f'libitina-{release}-{arch}-wise_bundle{suffix}.tar.gz'


def artifact_request(name):
    artifact, digest = latest_artifact(name)
    log(f'Found {name} (artifact {artifact["id"]}, created {artifact["created_at"]}).')
    return {'url': signed_url(artifact['id']), 'name': name, 'id': artifact['id'],
            'size': artifact['size_in_bytes'], 'digest': digest}


def validate_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or any(character.isspace() or ord(character) < 32 for character in url)):
        raise RuntimeError('Enter an HTTPS bundle URL without embedded credentials.')


def fetch(url, destination, *, resume=False):
    validate_url(url)
    if shutil.which('aria2c'):
        log('Downloading with aria2c…')
        command = ['aria2c', '--no-conf', '--input-file=-', '--auto-file-renaming=false',
                   '--max-connection-per-server=4', '--split=4', '--min-split-size=8M',
                   '--file-allocation=none', '--console-log-level=warn', '--download-result=hide',
                   f'--dir={destination.parent}', f'--continue={str(resume).lower()}']
        config = f'{url}\n  out={destination.name}\n'
    else:
        log('Downloading with curl…')
        command = ['curl', '-q', '--config', '-', '--fail', '--location',
                   '--proto', '=https', '--proto-redir', '=https', '--output', str(destination)]
        if resume:
            command += ['--continue-at', '-']
        config = f'url = {json.dumps(url)}\n'
    if subprocess.run(command, input=config, text=True).returncode:
        raise RuntimeError('The bundle download failed.')


def fetch_artifact(request, destination, *, resume=False):
    size, digest = request['size'], request['digest']
    if not matches_artifact(destination, size, digest):
        fetch(request['url'], destination, resume=resume)
        if not matches_artifact(destination, size, digest):
            raise RuntimeError(f'GitHub artifact size or SHA-256 did not match: {destination}')


@contextmanager
def bundle_stream(download, name=None):
    if name and is_zipfile(download):
        with ZipFile(download) as archive, archive.open(name) as stream:
            yield stream
    else:
        with download.open('rb') as stream:
            yield stream


def download(home, name):
    destination = home / name
    with (home / f'.{name}.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('This bundle downloader is already running.') from error
        request = artifact_request(name)
        if matches_artifact(destination, request['size'], request['digest']):
            log(f'Bundle already downloaded and SHA-256 verified: {destination}')
            return
        partial = home / f'.{name}.{request["id"]}.part'
        fetch_artifact(request, partial, resume=True)
        if is_zipfile(partial):
            with tempfile.TemporaryDirectory(prefix='.wise-bundle-', dir=home) as directory:
                temporary = Path(directory) / name
                with bundle_stream(partial, name) as stream, temporary.open('xb') as output:
                    shutil.copyfileobj(stream, output, length=1024**2)
                temporary.replace(destination)
            partial.unlink()
        else:
            partial.replace(destination)
        log(f'Bundle ready: {destination}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', choices=('trixie', 'forky'), default='trixie')
    parser.add_argument('--arch', choices=('amd64', 'arm64'), default='amd64')
    parser.add_argument('--rootless', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--debug', action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    try:
        download(Path.home(), bundle_name(args.release, args.arch,
                                         rootless=args.rootless, debug=args.debug))
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or '').strip()
        if error.cmd[0] == 'gh':
            sys.exit(f'GitHub CLI request failed. Check your login with gh auth status.\n{detail}')
        sys.exit(f'Could not request the artifact URL from GitHub.\n{detail}')
    except (OSError, RuntimeError, ValueError, KeyError, BadZipFile) as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit('\nDownload interrupted. Run this script again to resume.')


if __name__ == '__main__':
    main()
