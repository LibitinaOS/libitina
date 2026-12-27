#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Download the latest amd64 Trixie Wise Full rootless debug ISO to your home directory."""

import fcntl
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import urlencode, urlsplit


REPO = 'LibitinaOS/libitina'
ISO_NAME = 'libitina-trixie-amd64-wise_full-rootless-debug.iso'


def latest_artifact():
    query = urlencode({'name': ISO_NAME, 'per_page': 100})
    result = subprocess.run(
        ['gh', 'api', '--hostname', 'github.com', '--paginate', '--slurp',
         f'repos/{REPO}/actions/artifacts?{query}'],
        check=True, capture_output=True, text=True,
    )
    artifacts = (artifact for page in json.loads(result.stdout) for artifact in page['artifacts']
                 if artifact['name'] == ISO_NAME and not artifact['expired'])
    latest = max(artifacts, key=lambda item: (item['created_at'], item['id']), default=None)
    if latest is None:
        raise RuntimeError(f'No unexpired artifact named {ISO_NAME} was found in {REPO}.')
    digest = re.fullmatch(r'sha256:([0-9a-fA-F]{64})', latest.get('digest') or '')
    if digest is None:
        raise RuntimeError('GitHub did not provide a valid SHA-256 digest for the artifact.')
    return latest['id'], latest['size_in_bytes'], digest[1].lower()


def signed_url(artifact_id):
    token = subprocess.run(['gh', 'auth', 'token', '--hostname', 'github.com'],
                           check=True, capture_output=True, text=True).stdout.strip()
    endpoint = f'https://api.github.com/repos/{REPO}/actions/artifacts/{artifact_id}/zip'
    result = subprocess.run(
        ['curl', '-q', '--config', '-', '--fail', '--silent', '--show-error', '--max-time', '30',
         '--output', '/dev/null', '--write-out', '%{redirect_url}', endpoint],
        input=f'header = "Authorization: Bearer {token}"\n',
        check=True, capture_output=True, text=True,
    )
    url = result.stdout.strip()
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


def download(home):
    artifact_id, size, digest = latest_artifact()
    destination = home / ISO_NAME
    partial = home / f'.{ISO_NAME}.{artifact_id}.part'
    if matches_artifact(destination, size, digest):
        print(f'Already downloaded and verified {destination}')
        return

    print(f'Downloading artifact {artifact_id} ({size / 1024**3:.2f} GiB)…', flush=True)
    url = signed_url(artifact_id)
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
    if not matches_artifact(partial, size, digest):
        raise RuntimeError(f'The downloaded file did not match the artifact size and SHA-256. '
                           f'Inspect or remove {partial} before retrying.')
    partial.replace(destination)
    print(f'Saved and verified {destination}')


def main():
    missing = [tool for tool in ('gh', 'curl', 'aria2c') if shutil.which(tool) is None]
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
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit('\nDownload interrupted. Run this script again to resume.')


if __name__ == '__main__':
    main()
