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

"""Yui watch face and compact application launcher."""

import argparse
import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

from backend import ApplicationCatalog
from launcher_control import LauncherControl
from lock_state import LockStateMonitor
from shell_widgets import ClockLabel, application_icon, launch_from_launcher


CSS = b"""
.yui-watch {
    background-color: #101116;
    color: #f5f5fa;
}
.yui-watch .clock {
    font-size: 36px;
    font-weight: bold;
}
.yui-watch button {
    border-radius: 24px;
    padding: 6px;
    min-width: 32px;
    min-height: 32px;
}
"""


class WatchShell(Gtk.Window, ApplicationCatalog):
    def __init__(self, *, windowed=False):
        super().__init__(title="Yui Watch", default_width=240, default_height=240)
        self.set_decorated(windowed)
        if not windowed:
            self.fullscreen()

        self.get_style_context().add_class("yui-watch")
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        screen = self.get_screen()
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.connect("destroy", lambda *_: Gtk.StyleContext.remove_provider_for_screen(screen, provider))

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                         margin_start=8, margin_end=8, margin_top=8, margin_bottom=8)
        self.add(layout)
        self._pages = Gtk.Stack(homogeneous=False)
        layout.pack_start(self._pages, True, True, 0)
        self._pages.add_named(ClockLabel(), "face")

        self._scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          vscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           row_spacing=6, column_spacing=6, max_children_per_line=4,
                           halign=Gtk.Align.CENTER, valign=Gtk.Align.START)
        grid.set_vadjustment(self._scroll.get_vadjustment())
        for app in self._applications():
            button = Gtk.Button(tooltip_text=app.get_display_name())
            button.get_accessible().set_name(app.get_display_name())
            icon = application_icon(app, Gtk.IconSize.DIALOG)
            icon.set_pixel_size(30)
            button.add(icon)
            button.connect("clicked", self._launch_app, app)
            grid.add(button)
        self._scroll.add(grid)
        self._scroll.get_child().set_shadow_type(Gtk.ShadowType.NONE)
        self._pages.add_named(self._scroll, "apps")

        self._side_button = Gtk.GestureMultiPress.new(self)
        self._side_button.set_button(2)
        self._side_button.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._side_button.connect("released", self._toggle_home)
        self.connect("key-press-event", self._on_key_press)

        self._locked = True
        self._launcher_control = LauncherControl(self)
        self._lock_watch = LockStateMonitor(self._set_locked)
        self.connect("destroy", self._on_destroy)

    def _show_face(self):
        self._pages.set_visible_child_name("face")
        self._scroll.get_vadjustment().set_value(0)
        
    def _toggle_home(self, *_args):
        if self._pages.get_visible_child_name() == "apps":
            self._show_face()
        else:
            self.open()

    def _on_key_press(self, _window, event):
        if event.keyval == Gdk.KEY_Home:
            self._toggle_home()
            return True
        if event.keyval == Gdk.KEY_Escape and self._pages.get_visible_child_name() == "apps":
            self._show_face()
            return True
        return False

    def open(self):
        if not self._locked:
            self._pages.set_visible_child_name("apps")
            self.present()

    def _launch_app(self, _button, app):
        if not self._locked:
            launch_from_launcher(self, app, self._show_face)

    def _set_locked(self, locked):
        self._locked = locked
        if locked:
            self.hide()
        else:
            self.show_all()
            self._show_face()

    def _on_destroy(self, *_args):
        self._launcher_control.close()
        self._lock_watch.close()


def main(*, windowed=False):
    from lille import LilleProtection

    os.environ["YUI_INTERFACE"] = "watch"
    protection = LilleProtection()
    shell = WatchShell(windowed=windowed)
    shell.connect("destroy", lambda *_: Gtk.main_quit())
    try:
        Gtk.main()
    finally:
        shell.destroy()
        protection.close()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windowed", action="store_true", help="preview in a decorated window")
    raise SystemExit(main(windowed=parser.parse_args().windowed))
