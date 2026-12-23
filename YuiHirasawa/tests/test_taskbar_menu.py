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

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.environ.get("YUI_RUN_GTK_TESTS") == "1", "requires a GTK display")
class TaskbarMenuTests(unittest.TestCase):
    def test_independent_flags(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        self.addCleanup(sys.path.pop, 0)
        import desktop
        import settings
        from gi.repository import Gtk

        class Bar(desktop.Taskbar):
            def __init__(self):
                Gtk.Window.__init__(self)
                self._screen_locked = False

        for menu in (False, True):
            for hide in (False, True):
                flags = {"yui_rightclick_tb_menu": menu, "yui_hide_tb_elements": hide}
                with self.subTest(**flags), tempfile.TemporaryDirectory() as directory, \
                        patch.object(settings, "CONFIG_PATH", Path(directory) / "config.json"), \
                        patch.object(desktop, "get_choice", lambda key: "enabled" if flags[key] else "disabled"):
                    bar = Bar()
                    self.addCleanup(bar.destroy)
                    box = Gtk.Box()
                    bar.add(box)
                    widgets = [Gtk.Button() for _ in range(3)]
                    for widget in widgets:
                        box.add(widget)
                    config = settings.load_config()
                    config.update(taskbar_show_workspace=False, taskbar_show_tray=False,
                                  taskbar_show_clock=False)
                    settings.save_config(config)
                    with patch.object(bar, "connect", wraps=bar.connect) as connect:
                        bar._setup_taskbar_preferences(*widgets)
                        self.assertEqual(connect.called, menu)
                    box.show_all()
                    self.assertEqual([w.get_visible() for w in widgets], [not hide] * 3)
                    if not menu:
                        continue
                    with patch.object(Gtk.Menu, "popup_at_pointer"):
                        self.assertFalse(bar._open_taskbar_menu(bar, SimpleNamespace(button=1)))
                        self.assertTrue(bar._open_taskbar_menu(bar, SimpleNamespace(button=3)))
                    items = bar._taskbar_menu.get_children()
                    self.assertEqual(len(items), 5)
                    for item in items:
                        self.assertFalse(item.get_active())
                        item.activate()
                    saved = settings.load_config()
                    self.assertTrue(all(saved[key] for key in bar._TASKBAR_OPTIONS))
                    self.assertTrue(all(w.get_visible() for w in widgets))
                    items[-1].activate()
                    box.show_all()
                    self.assertEqual([w.get_visible() for w in widgets], [True, True, not hide])
