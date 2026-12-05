# LibitinaOS BuildTool - operating system image build tools.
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

"""Verify global appearance assets and defaults in a staged guest filesystem."""
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import call, patch

from test_cleanup import builder


class ThemeTests(unittest.TestCase):
    def test_global_install_and_account_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = Path(builder.__file__).resolve().parents[1]
            relative = 'Applications/Internal/Global/DeletescapeUiThemeInstall/themes'
            source = repo / relative
            shutil.copytree(source, root / 'usr/share/libitina' / relative)
            fonts = repo / 'Fonts/InclusiveSans'
            shutil.copytree(fonts, root / 'usr/share/libitina/Fonts/InclusiveSans')
            with patch.object(builder, 'run') as run:
                builder.install_desktop_appearance(root)
            for name in ('DeletescapeUi', 'DeletescapeUi-Dark'):
                for stylesheet in ('gtk.css', 'gtk-dark.css'):
                    self.assertTrue((root / 'usr/share/themes' / name / 'gtk-4.0' / stylesheet).is_file())
                for asset in (source / name).rglob('*'):
                    if asset.is_file():
                        installed = root / 'usr/share/themes' / name / asset.relative_to(source / name)
                        self.assertEqual(installed.read_bytes(), asset.read_bytes())
            font_dir = 'usr/share/fonts/truetype/inclusive-sans'
            for font in fonts.glob('*.ttf'):
                self.assertEqual((root / font_dir / font.name).read_bytes(), font.read_bytes())
            for toolkit in ('gtk-3.0', 'gtk-4.0'):
                system = root / 'etc' / toolkit / 'settings.ini'
                skeleton = root / 'etc/skel/.config' / toolkit / 'settings.ini'
                for path in (system, skeleton):
                    settings = path.read_text()
                    self.assertIn('gtk-theme-name=DeletescapeUi\n', settings)
                    self.assertIn('gtk-application-prefer-dark-theme=false\n', settings)
                self.assertIn('gtk-font-name=Inclusive Sans 11\n', system.read_text())
            override = (root / 'usr/share/glib-2.0/schemas/99_libitina.gschema.override').read_text()
            self.assertIn("gtk-theme='DeletescapeUi'", override)
            self.assertIn("font-name='Inclusive Sans 11'", override)
            self.assertEqual(run.call_args_list, [
                call('chroot', root, 'fc-cache', '/' + font_dir),
                call('chroot', root, 'glib-compile-schemas', '/usr/share/glib-2.0/schemas'),
            ])
