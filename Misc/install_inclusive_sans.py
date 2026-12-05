#!/usr/bin/env python3
# LibitinaOS - a Linux operating system for multiple device classes.
# Copyright (C) 2026 Pixel Prowler
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

"""Install Inclusive Sans and set it as the system-wide GTK interface font."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess

from setup import atomic_write, update_keyfile_setting

SOURCE = Path(__file__).resolve().parents[1] / 'Fonts' / 'InclusiveSans'
INSTALL_ROOT = Path('/')
FONT_DIRECTORY = 'usr/share/fonts/truetype/inclusive-sans'
INTERFACE_FONT = 'Inclusive Sans 11'
INTERFACE_SCHEMA = 'org.gnome.desktop.interface'


def set_font_default(path, section, key, value):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        contents = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        contents = ''
    atomic_write(path, update_keyfile_setting(contents, section, key, value), 0o644)


def main():
    destination = INSTALL_ROOT / FONT_DIRECTORY
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=f'Installs fonts to {destination}. Run as root with Fontconfig installed.',
    )
    parser.parse_args()

    if os.geteuid() != 0:
        parser.error('run this installer as root')
    fc_cache = shutil.which('fc-cache')
    if fc_cache is None:
        parser.error('fc-cache is required. Install Fontconfig and try again.')

    schemas = INSTALL_ROOT / 'usr/share/glib-2.0/schemas'
    has_interface_schema = (schemas / f'{INTERFACE_SCHEMA}.gschema.xml').is_file()
    if has_interface_schema:
        compile_schemas = shutil.which('glib-compile-schemas')
        if compile_schemas is None:
            parser.error('glib-compile-schemas is required to apply the GNOME interface font default')

    try:
        shutil.copytree(SOURCE, destination, dirs_exist_ok=True)
        subprocess.run([fc_cache, '-f', str(destination)], check=True)
        for toolkit in ('gtk-3.0', 'gtk-4.0'):
            set_font_default(INSTALL_ROOT / 'etc' / toolkit / 'settings.ini',
                             'Settings', 'gtk-font-name', INTERFACE_FONT)
        if has_interface_schema:
            set_font_default(schemas / '99_libitina.gschema.override', INTERFACE_SCHEMA,
                             'font-name', f"'{INTERFACE_FONT}'")
            subprocess.run([compile_schemas, str(schemas)], check=True)
    except (OSError, UnicodeError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')
    except subprocess.CalledProcessError as error:
        parser.exit(1, f'{parser.prog}: {Path(error.cmd[0]).name} exited with status {error.returncode}\n')

    print(f'Installed Inclusive Sans in {destination} and set the GTK 3 and GTK 4 font defaults.')
    if not has_interface_schema:
        print('GNOME interface font settings are unavailable because its GSettings schema is missing.')


if __name__ == '__main__':
    main()
