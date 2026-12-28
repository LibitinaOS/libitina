#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Download the latest amd64 Trixie Wise Full rootless debug ISO to your home directory."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import urlencode, urlsplit
from zipfile import BadZipFile, ZipFile, is_zipfile


REPO = 'LibitinaOS/libitina'
ISO_NAME = 'libitina-trixie-amd64-wise_full-rootless-debug.iso'
# Older downloads used this name regardless of the artifact's actual format.
ARCHIVE_NAME = f'{ISO_NAME}.zip'


def log(message):
    print(f'[INFO] {message}', flush=True)


def github_request(endpoint, token, *options):
    if not re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', token):
        raise RuntimeError('The GitHub authentication token has an invalid format.')
    return subprocess.run(
        ['curl', '-q', '--config', '-', '--fail', '--silent', '--show-error', '--max-time', '30',
         *options, f'https://api.github.com/{endpoint}'],
        input=f'header = "Authorization: Bearer {token}"\n',
        check=True, capture_output=True, text=True,
    ).stdout


def artifact_pages(name):
    query = urlencode({'name': name, 'per_page': 100})
    endpoint = f'repos/{REPO}/actions/artifacts?{query}'
    token = os.environ.get('GH_AUTH')
    if token is None:
        if not shutil.which('gh'):
            raise RuntimeError('Set GH_AUTH to a GitHub token or install and authenticate gh.')
        result = subprocess.run(
            ['gh', 'api', '--hostname', 'github.com', '--paginate', '--slurp', endpoint],
            check=True, capture_output=True, text=True,
        )
        yield from json.loads(result.stdout)
        return
    page = 1
    while True:
        result = json.loads(github_request(f'{endpoint}&page={page}', token))
        yield result
        if len(result['artifacts']) < 100:
            return
        page += 1


def latest_artifact(name=ISO_NAME):
    log(f'Searching for the latest GitHub Actions artifact named {name}...')
    artifacts = (artifact for page in artifact_pages(name) for artifact in page['artifacts']
                 if artifact['name'] == name and not artifact['expired'])
    latest = max(artifacts, key=lambda item: (item['created_at'], item['id']), default=None)
    if latest is None:
        raise RuntimeError(f'No unexpired artifact named {name} was found in {REPO}.')
    digest = re.fullmatch(r'sha256:([0-9a-fA-F]{64})', latest.get('digest') or '')
    if digest is None:
        raise RuntimeError('GitHub did not provide a valid SHA-256 digest for the artifact.')
    return latest, digest[1].lower()


def signed_url(artifact_id):
    token = os.environ.get('GH_AUTH')
    if token is None:
        token = subprocess.run(['gh', 'auth', 'token', '--hostname', 'github.com'],
                               check=True, capture_output=True, text=True).stdout.strip()
    endpoint = f'repos/{REPO}/actions/artifacts/{artifact_id}/zip'
    url = github_request(endpoint, token, '--output', '/dev/null',
                         '--write-out', '%{redirect_url}').strip()
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or any(
            character.isspace() for character in url):
        raise RuntimeError('GitHub did not return an HTTPS download URL.')
    return url


def matches_artifact(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == digest


def save_iso(artifact, destination):
    if not is_zipfile(artifact):
        with artifact.open('rb') as stream:
            stream.seek(16 * 2048 + 1)
            if stream.read(5) != b'CD001':
                raise RuntimeError('The verified artifact is neither an ISO 9660 image nor a ZIP.')
        artifact.replace(destination)
    else:
        temporary = destination.with_name(f'.{destination.name}.extracting')
        with ZipFile(artifact) as archive:
            with archive.open(ISO_NAME) as source, temporary.open('wb') as output:
                shutil.copyfileobj(source, output, length=1024**2)
        temporary.replace(destination)
    log(f'ISO ready: {destination}')


def download(home):
    latest, digest = latest_artifact()
    artifact_id = latest['id']
    size = latest['size_in_bytes']
    destination = home / ISO_NAME
    if destination.is_dir():
        log(f'{destination} is a directory. Using a separate filename for the ISO.')
        destination = home / f'{Path(ISO_NAME).stem}-image.iso'
    legacy = home / ARCHIVE_NAME
    partial = home / f'.{ARCHIVE_NAME}.{artifact_id}.part'
    if not partial.exists():
        partial = home / f'.{ISO_NAME}.{artifact_id}.part'

    log('Found GitHub Actions artifact:')
    log(f'  Repository:    {REPO}')
    log(f'  Artifact:      {latest["name"]}')
    log(f'  Artifact ID:   {artifact_id}')
    log(f'  Created:       {latest["created_at"]}')
    log(f'  Size:          {size / 1024**3:.2f} GiB ({size:,} bytes)')
    log(f'  SHA-256:       {digest}')
    workflow_run = latest.get('workflow_run') or {}
    if workflow_run.get('id'):
        log(f'  Workflow run:  https://github.com/{REPO}/actions/runs/{workflow_run["id"]}')
    log(f'  Destination:   {destination}')

    if matches_artifact(destination, size, digest):
        log(f'ISO already downloaded and SHA-256 verified: {destination}')
        return

    for artifact in (legacy, partial):
        if matches_artifact(artifact, size, digest):
            log(f'Using SHA-256 verified artifact: {artifact}')
            save_iso(artifact, destination)
            return

    if partial.exists():
        log(f'Partial download found ({partial.stat().st_size / 1024**2:.1f} MiB); attempting resume.')
    log('Requesting authenticated download URL...')
    url = signed_url(artifact_id)
    log('Starting artifact download with aria2c (up to 4 connections)...')
    result = subprocess.run(
        ['aria2c', '--no-conf', '--input-file=-', '--continue=true', '--auto-file-renaming=false',
         '--max-connection-per-server=4', '--split=4', '--min-split-size=8M',
         '--file-allocation=none', '--console-log-level=warn', '--download-result=hide',
         f'--dir={home}'],
        input=f'{url}\n  out={partial.name}\n  checksum=sha-256={digest}\n', text=True,
    )
    if result.returncode:
        raise RuntimeError(f'aria2 exited with status {result.returncode}. '
                           'Run this script again to request a fresh URL and resume.')
    log('Verifying downloaded artifact size and SHA-256...')
    if not matches_artifact(partial, size, digest):
        raise RuntimeError(f'The downloaded file did not match the artifact size and SHA-256. '
                           f'Inspect or remove {partial} before retrying.')
    log('SHA-256 verification successful.')
    save_iso(partial, destination)


def main():
    missing = [tool for tool in ('curl', 'aria2c') if shutil.which(tool) is None]
    if missing:
        sys.exit(f'Missing required tools: {", ".join(missing)}')
    home = Path.home()
    try:
        with (home / f'.{ISO_NAME}.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError('This ISO downloader is already running.') from error
            download(home)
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
