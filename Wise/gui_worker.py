#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Privileged installer worker for the Wise GTK wizard."""

import json
import os
from pathlib import Path
import sys

import install as wise


def send(event, **fields):
    print(json.dumps({'event': event, **fields}), flush=True)


def confirm(plan):
    send('review', disk=plan.disk, action=wise.confirmation_action(plan))
    return sys.stdin.readline().strip() == 'approve'


def main():
    if os.geteuid() != 0:
        raise SystemExit('Wise installer authorization is required.')
    try:
        if sys.argv[1:] != ['--mount-namespace']:
            wise.require({'unshare': 'util-linux'})
            wise.enter_mount_namespace(__file__)
        request = json.loads(sys.stdin.readline())
        wise.require_install_tools()
        ota = request['mode'] == 'ota'
        source = None if ota else wise.image_source(request['image'], request['partition'])
        wise.run_install(source, request.get('disk'), request['mode'],
                         work_dir=Path(request['work_dir']),
                         backup_dir=Path('/var/tmp' if ota else request['backup_dir']),
                         confirm=confirm, output=lambda message: send('output', message=message),
                         progress=lambda stage, fraction: send('progress', stage=stage, fraction=fraction),
                         expected_identity=None if ota else tuple(request['identity']))
    except wise.InstallCancelled:
        send('result', status='cancelled')
    except (wise.InstallError, OSError, ValueError, KeyError) as error:
        send('output', message=str(error))
        send('result', status='failed')
    else:
        send('result', status='done')


if __name__ == '__main__':
    main()
