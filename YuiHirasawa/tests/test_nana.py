# YuiHirasawa - the LibitinaOS graphical shell.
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

"""Check Nana channel art precedence with actual desktop entries and PNGs."""

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tv
from gi.repository import GdkPixbuf, Gio


class NanaTests(unittest.TestCase):
    def test_running_select_activates_or_opens_options_on_release(self):
        launcher = Mock()
        button = Mock()
        launcher._running_buttons = {"player": button}
        launcher.get_focus.return_value = button
        event = SimpleNamespace(keyval=tv.Gdk.KEY_Return)
        for elapsed in (100_000, tv.SELECT_HOLD_USEC):
            launcher.reset_mock()
            launcher._held_window = (event.keyval, "player", 1_000_000)
            with patch.object(tv.GLib, "get_monotonic_time", return_value=1_000_000 + elapsed):
                self.assertTrue(tv.TVLauncher._on_key_release(launcher, None, event))
            self.assertIsNone(launcher._held_window)
            if elapsed < tv.SELECT_HOLD_USEC:
                launcher._manage_running.assert_called_once_with("player", "activate")
                launcher._show_running_options.assert_not_called()
            else:
                launcher._show_running_options.assert_called_once_with("player", event)
                launcher._manage_running.assert_not_called()

    def test_wordmarks(self):
        for mode, expected in (
            ("nana", ("Nana", False)),
            ("libitina", ("LibitinaOS", True)),
            ("custom", ("Living Room", False)),
            ("custom_medium", ("Living Room", True)),
        ):
            with self.subTest(mode=mode):
                self.assertEqual(tv._wordmark({"nana_wordmark": mode, "nana_custom_text": "Living Room"}),
                                 expected)
        self.assertEqual(tv._wordmark({"nana_wordmark": "custom_medium", "nana_custom_text": " "}),
                         ("Nana", False))

    def test_banner_filter(self):
        launcher = Mock()
        launcher._applications.return_value = ['plain', 'custom']
        launcher._app_tile.side_effect = lambda app, banner: app
        with patch.object(tv, '_nana_banner', side_effect=lambda app: None if app == 'plain' else object()):
            launcher._banners_only = False
            self.assertEqual(tv.TVLauncher._app_tiles(launcher), ['plain', 'custom'])
            launcher._banners_only = True
            self.assertEqual(tv.TVLauncher._app_tiles(launcher), ['custom'])
            launcher._applications.return_value = ['plain']
            self.assertEqual(tv.TVLauncher._app_tiles(launcher), [])

    def test_banner_priority_and_fallback(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(tv, 'NANA_OVERRIDES', Path(directory)):
            root = Path(directory)
            desktop = root / 'player.desktop'
            banner = root / 'custom banner.png'
            override = root / 'player.desktop.png'
            entry = '[Desktop Entry]\nType=Application\nName=Player\nExec=true\n'
            desktop.write_text(entry + f'X-LibitinaOS-NanaIcon={banner}\n')
            app = Gio.DesktopAppInfo.new_from_filename(str(desktop))
            for path, color in ((banner, 0xff0000ff), (override, 0x00ff00ff)):
                image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 16, 9)
                image.fill(color)
                image.savev(str(path), 'png', [], [])
            self.assertEqual(tv._nana_banner(app).get_pixels()[:3], b'\xff\x00\x00')
            banner.write_bytes(b'bad png')
            self.assertEqual(tv._nana_banner(app).get_pixels()[:3], b'\x00\xff\x00')
            desktop.write_text(entry)
            app = Gio.DesktopAppInfo.new_from_filename(str(desktop))
            self.assertIsNotNone(tv._nana_banner(app))
            override.unlink()
            self.assertIsNone(tv._nana_banner(app))
