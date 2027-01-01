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

"""Locker lifetime, shell gating, and initial lock-state discovery."""

import ast
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import Mock


class CalendarPaneTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "calendar_pane.py"
        tree = ast.parse(path.read_text())
        node = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        self.clock = Mock()
        self.clock.now.return_value = datetime(2026, 12, 31, 23, 59)
        namespace = dict(datetime=self.clock, GLib=Mock(SOURCE_CONTINUE=True),
                         system_clock_time=lambda now: now.strftime("%H:%M"))
        self.namespace = namespace
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), namespace)
        self.pane = namespace["CalendarPane"].__new__(namespace["CalendarPane"])
        self.pane.time_label = Mock()
        self.pane.date_label = Mock()
        self.pane.calendar = Mock()
        self.pane.calendar.get_date.return_value = (2026, 11, 31)
        self.pane._date = None

    def test_open_uses_supported_gtk3_calendar_api(self):
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk
        except (ImportError, ValueError):
            self.skipTest("GTK 3 introspection is unavailable")
        # Validate calendar calls against GTK 3 without requiring a display.
        calendar = Mock(spec=Gtk.Calendar)
        calendar.get_date.return_value = (2026, 11, 31)
        gtk = Mock()
        gtk.Calendar.return_value = calendar
        gtk.CalendarDisplayOptions = Gtk.CalendarDisplayOptions
        self.namespace.update(
            Gtk=gtk, GtkLayerShell=Mock(), ClockLabel=Mock(), tr=str,
            _prepare_launcher_dialog=Mock(), round_window_corners=Mock(),
            slide_panel_from_right=Mock())
        pane = self.namespace["CalendarPane"](Mock())
        pane.toggle()
        calendar.set_display_options.assert_called_once_with(
            Gtk.CalendarDisplayOptions.SHOW_HEADING
            | Gtk.CalendarDisplayOptions.SHOW_DAY_NAMES)
        pane.dialog.show_all.assert_called_once()
        pane.dialog.present.assert_called_once()
        self.namespace["GLib"].timeout_add_seconds.assert_called_once_with(1, pane._update)

    def test_midnight_updates_date_and_mark_without_changing_browsed_month(self):
        self.pane._update()
        self.pane.calendar.mark_day.assert_called_once_with(31)
        self.clock.now.return_value = datetime(2027, 1, 1, 0, 0)
        self.pane.calendar.reset_mock()
        self.pane.calendar.get_date.return_value = (2026, 10, 15)
        self.pane._update()
        self.pane.time_label.set_text.assert_called_with("00:00")
        self.pane.date_label.set_text.assert_called_with("Friday, January 1, 2027")
        self.pane.calendar.clear_marks.assert_called_once()
        self.pane.calendar.mark_day.assert_not_called()
        self.pane.calendar.select_month.assert_not_called()
        self.pane.calendar.select_day.assert_not_called()

    def test_open_calendar_follows_today_across_day_month_and_year_boundaries(self):
        for previous, current, date_label in (
            (datetime(2026, 12, 30, 23, 59), datetime(2026, 12, 31),
             "Thursday, December 31, 2026"),
            (datetime(2026, 11, 30, 23, 59), datetime(2026, 12, 1),
             "Tuesday, December 1, 2026"),
            (datetime(2026, 12, 31, 23, 59), datetime(2027, 1, 1),
             "Friday, January 1, 2027"),
        ):
            with self.subTest(current=current):
                calendar = self.pane.calendar
                old_selection = (previous.year, previous.month - 1, previous.day)
                new_selection = (current.year, current.month - 1, current.day)
                self.pane._date = previous.date()
                calendar.reset_mock()
                calendar.get_date.side_effect = [old_selection, new_selection]
                self.clock.now.return_value = current

                self.assertTrue(self.pane._update())

                self.pane.time_label.set_text.assert_called_with("00:00")
                self.pane.date_label.set_text.assert_called_with(date_label)
                calendar.select_month.assert_called_once_with(current.month - 1, current.year)
                calendar.select_day.assert_called_once_with(current.day)
                calendar.clear_marks.assert_called_once()
                calendar.mark_day.assert_called_once_with(current.day)

    def test_today_returns_to_current_month_and_day(self):
        self.pane._today()
        self.pane.calendar.select_month.assert_called_once_with(11, 2026)
        self.pane.calendar.select_day.assert_called_once_with(31)


if __name__ == "__main__":
    unittest.main()
