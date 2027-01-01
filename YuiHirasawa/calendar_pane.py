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

"""Desktop date and time pane, opened from the taskbar clock."""

from datetime import datetime

from gi.repository import Gdk, GLib, Gtk, GtkLayerShell

from settings import system_clock_time
from shell_widgets import (
    ClockLabel, _prepare_launcher_dialog, close_animated_panel,
    round_window_corners, slide_panel_from_right,
)
from yui_i18n import translator

tr = translator("yuihirasawa")


class CalendarPane:
    def __init__(self, parent):
        self.parent = parent
        self.dialog = None
        self._timer = None
        self._date = None
        self.button = Gtk.Button()
        self.button.get_style_context().add_class("system-status-button")
        self.button.add(ClockLabel())
        self.button.get_accessible().set_name(tr("Date and time"))
        self.button.connect("clicked", self.toggle)
        self.button.connect("hide", self.close)
        parent.connect("destroy", self.close)

    def toggle(self, *_args):
        if self.dialog is not None:
            self.close()
            return
        self.dialog = Gtk.Window(title=tr("Date and time"), transient_for=self.parent,
                                 destroy_with_parent=True)
        self.dialog.set_decorated(False)
        self.dialog.set_resizable(False)
        self.dialog.connect("destroy", self._closed)
        self.dialog.connect("delete-event", self.close)
        self.dialog.connect("key-press-event", self._key)
        _prepare_launcher_dialog(self.dialog, self.parent, "yui-calendar")
        round_window_corners(self.dialog)
        if GtkLayerShell.is_layer_window(self.dialog):
            for edge in (GtkLayerShell.Edge.RIGHT, GtkLayerShell.Edge.BOTTOM):
                GtkLayerShell.set_anchor(self.dialog, edge, True)
                GtkLayerShell.set_margin(self.dialog, edge, 8)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=16)
        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.time_label = Gtk.Label(xalign=0)
        self.time_label.set_single_line_mode(True)
        self.time_label.get_style_context().add_class("calendar-time")
        self.date_label = Gtk.Label(xalign=0)
        header.pack_start(self.time_label, False, False, 0)
        header.pack_start(self.date_label, False, False, 0)
        content.pack_start(header, False, False, 0)
        content.pack_start(Gtk.Separator(), False, False, 0)
        self.calendar = Gtk.Calendar()
        self.calendar.set_size_request(376, -1)
        self.calendar.get_style_context().add_class("calendar-grid")
        self.calendar.set_display_options(
            Gtk.CalendarDisplayOptions.SHOW_HEADING
            | Gtk.CalendarDisplayOptions.SHOW_DAY_NAMES)
        self.calendar.connect("month-changed", self._mark_today)
        content.pack_start(self.calendar, False, False, 0)
        footer = Gtk.Box(spacing=8)
        today = Gtk.Button(label=tr("Today"))
        today.connect("clicked", self._today)
        footer.pack_start(today, False, False, 0)
        close = Gtk.Button(label=tr("Close"))
        close.connect("clicked", self.close)
        footer.pack_end(close, False, False, 0)
        content.pack_end(footer, False, False, 0)
        self.dialog.add(content)
        provider = Gtk.CssProvider()
        provider.load_from_data(b"""
            .calendar-time {
                font-size: 2em;
                font-weight: 500;
                font-feature-settings: "tnum";
            }
            .calendar-grid {
                background: transparent;
                border: 0;
                padding: 0;
                font-feature-settings: "tnum";
            }
            .calendar-grid.day-number { padding: 7px 0; }
            .calendar-grid.header { font-weight: bold; }
            .calendar-grid.highlight {
                padding-bottom: 8px;
                color: alpha(currentColor, 0.75);
            }
            .calendar-grid:inconsistent { color: alpha(currentColor, 0.55); }
            .calendar-grid:selected {
                background-color: transparent;
                background-image: linear-gradient(@theme_selected_bg_color,
                                                  @theme_selected_bg_color);
                background-size: 65% 1.25em;
                background-position: center top;
                background-repeat: no-repeat;
                color: @theme_selected_fg_color;
            }
        """)
        self.time_label.get_style_context().add_provider(
            provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.calendar.get_style_context().add_provider(
            provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._date = None
        self._update()
        self._timer = GLib.timeout_add_seconds(1, self._update)
        slide_panel_from_right(self.dialog)
        self.dialog.show_all()
        self.dialog.present()

    def _update(self):
        now = datetime.now()
        self.time_label.set_text(system_clock_time(now))
        self.date_label.set_text(now.strftime("%A, %B %-d, %Y"))
        current_date = now.date()
        if current_date != self._date:
            previous_date = self._date
            self._date = current_date
            if previous_date is None or self.calendar.get_date() == (
                previous_date.year, previous_date.month - 1, previous_date.day
            ):
                self._select_date(current_date)
            else:
                self._mark_today()
        return GLib.SOURCE_CONTINUE

    def _mark_today(self, *_args):
        year, month, _day = self.calendar.get_date()
        self.calendar.clear_marks()
        if self._date and (year, month + 1) == (self._date.year, self._date.month):
            self.calendar.mark_day(self._date.day)

    def _today(self, *_args):
        self._select_date(datetime.now().date())

    def _select_date(self, date):
        self.calendar.select_month(date.month - 1, date.year)
        self.calendar.select_day(date.day)
        self._mark_today()

    def _key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            return self.close()
        return False

    def close(self, *_args):
        if self.dialog is not None:
            close_animated_panel(self.dialog, destroy=True)
        return True

    def _closed(self, *_args):
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        self.dialog = None
