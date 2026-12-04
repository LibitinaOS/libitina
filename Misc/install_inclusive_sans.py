#!/usr/bin/env python3
"""Install the bundled Inclusive Sans fonts system-wide and refresh Fontconfig."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess


SOURCE = Path(__file__).resolve().parents[1] / 'Fonts' / 'InclusiveSans'
DESTINATION = Path('/usr/share/fonts/truetype/inclusive-sans')


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=f'Installs to {DESTINATION}. Run as root with Fontconfig installed.',
    )
    parser.parse_args()

    if os.geteuid() != 0:
        parser.error('run this installer as root')
    fc_cache = shutil.which('fc-cache')
    if fc_cache is None:
        parser.error('fc-cache is required. Install Fontconfig and try again.')

    try:
        shutil.copytree(SOURCE, DESTINATION, dirs_exist_ok=True)
        subprocess.run([fc_cache, '-f', str(DESTINATION)], check=True)
    except OSError as error:
        parser.exit(1, f'{parser.prog}: {error}\n')
    except subprocess.CalledProcessError as error:
        parser.exit(1, f'{parser.prog}: fonts copied, but fc-cache exited with status {error.returncode}\n')

    print(f'Installed Inclusive Sans in {DESTINATION}.')


if __name__ == '__main__':
    main()
