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

"""Fullscreen Yui application launcher for keyboards and remote controls."""

import argparse

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell, Pango

from backend import ApplicationCatalog, WaylandWindowCollector
from control_center import StatusControls
from launcher_control import LauncherControl
from lock_state import LockStateMonitor
from power_menu import create_power_menu
from shell_widgets import ClockLabel, application_icon, attach_application_menu, launch_from_launcher
from wallpaper import Wallpaper


CSS = b"""
.yui-tv-content { background: rgba(0, 0, 0, 0.28); }
.yui-tv-content .clock, .yui-tv-heading {
    color: white;
    font-weight: bold;
    font-size: 26px;
}
button.yui-tv-tile {
    border: 3px solid transparent;
    border-radius: 10px;
    background: #242831;
    color: white;
    font-size: 17px;
    padding: 8px;
}
button.yui-tv-tile:focus, .yui-tv-header button:focus {
    border-color: #8cc8ff;
    background: #344b62;
}
"""
ARROWS = {
    Gdk.KEY_Left: (0, -1), Gdk.KEY_Right: (0, 1),
    Gdk.KEY_Up: (-1, 0), Gdk.KEY_Down: (1, 0),
    Gdk.KEY_KP_Left: (0, -1), Gdk.KEY_KP_Right: (0, 1),
    Gdk.KEY_KP_Up: (-1, 0), Gdk.KEY_KP_Down: (1, 0),
}


class TVLauncher(Gtk.Window, ApplicationCatalog):
    TITLE = "Yui TV"
    TILE_WIDTH = 170
    TILE_HEIGHT = 100
    SPACING = 14

    def __init__(self, *, windowed=False):
        super().__init__(title=self.TITLE)
        self.set_default_size(1280, 720)
        self.set_decorated(windowed)
        self._locked = True
        self._columns = 0
        self._resize_source = None
        self._spacer = Gtk.Box()
        self._last_tile = None
        self._windows = WaylandWindowCollector() if GtkLayerShell.is_supported() else None

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        screen = self.get_screen()
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.connect("destroy", lambda *_: Gtk.StyleContext.remove_provider_for_screen(screen, provider))

        overlay = Gtk.Overlay()
        overlay.add(Wallpaper())
        self.add(overlay)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        content.get_style_context().add_class("yui-tv-content")
        overlay.add_overlay(content)
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        frame.set_border_width(32)
        content.pack_start(frame, True, True, 0)

        header = Gtk.Box(spacing=16)
        header.get_style_context().add_class("yui-tv-header")
        heading = Gtk.Label(label="Applications", xalign=0)
        heading.get_style_context().add_class("yui-tv-heading")
        header.pack_start(heading, True, True, 0)
        header.pack_start(ClockLabel(), False, False, 0)

        self._status_controls = StatusControls(self, 24)
        self._gear = Gtk.Button(tooltip_text="Control Center", sensitive=False)
        gear_icon = Gtk.Image.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON)
        gear_icon.set_pixel_size(24)
        self._gear.add(gear_icon)
        self._gear.get_accessible().set_name("Control Center")
        self._gear.connect("clicked", self._status_controls.show)
        header.pack_start(self._gear, False, False, 0)

        self._power = Gtk.MenuButton()
        self._power.set_tooltip_text("Power options")
        self._power.add(Gtk.Image.new_from_icon_name("system-shutdown-symbolic", Gtk.IconSize.BUTTON))
        self._power.set_popup(create_power_menu(self, lambda: None))
        header.pack_start(self._power, False, False, 0)
        self._header_buttons = (self._gear, self._power)
        frame.pack_start(header, False, False, 0)

        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        frame.pack_start(self._scroll, True, True, 0)
        self._grid = Gtk.Grid(column_spacing=self.SPACING, row_spacing=self.SPACING,
                              column_homogeneous=True, valign=Gtk.Align.START)
        self._grid.set_focus_vadjustment(self._scroll.get_vadjustment())
        self._scroll.add(self._grid)
        self._tiles = [self._app_tile(app) for app in self._applications()]
        self._layout_tiles(6)
        if self._tiles:
            self.set_focus(self._tiles[0])
        self._scroll.connect("size-allocate", self._on_resize)

        self.connect("key-press-event", self._on_key_press)
        self.connect("destroy", self._on_destroy)
        if not windowed:
            self.fullscreen()
        self._launcher_control = LauncherControl(self)
        self._lock_watch = LockStateMonitor(self._set_locked)

    def _app_tile(self, app):
        tile = Gtk.Button(tooltip_text=app.get_display_name())
        tile.set_size_request(-1, self.TILE_HEIGHT)
        tile.get_style_context().add_class("yui-tv-tile")
        content = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        icon = application_icon(app, Gtk.IconSize.DIALOG)
        icon.set_pixel_size(42)
        content.pack_start(icon, False, False, 0)
        label = Gtk.Label(label=app.get_display_name(), xalign=0, ellipsize=Pango.EllipsizeMode.END)
        label.set_max_width_chars(13)
        content.pack_start(label, True, True, 0)
        tile.add(content)
        tile.connect("clicked", self._launch_app, app)
        attach_application_menu(tile, self, app, self._launch_app)
        return tile

    def _layout_tiles(self, columns):
        if columns == self._columns:
            return
        focused = self.get_focus()
        self._columns = columns
        for child in self._grid.get_children():
            self._grid.remove(child)
        for index, tile in enumerate(self._tiles):
            row, column = divmod(index, columns)
            self._grid.attach(tile, column, row, 1, 1)
        if 0 < len(self._tiles) < columns:
            # Keep the first row aligned even when few apps are installed.
            self._grid.attach(self._spacer, columns - 1, 0, 1, 1)
        self._grid.show_all()
        if focused in self._tiles:
            focused.grab_focus()

    def _on_resize(self, _widget, _allocation):
        if self._resize_source is None:
            self._resize_source = GLib.idle_add(self._resize_grid)

    def _resize_grid(self):
        self._resize_source = None
        viewport = self._scroll.get_child()
        width = viewport.get_allocated_width()
        columns = (width + self.SPACING) // (self.TILE_WIDTH + self.SPACING)
        self._layout_tiles(max(1, min(10, columns)))
        return GLib.SOURCE_REMOVE

    def _on_key_press(self, _window, event):
        key = event.keyval
        if key == Gdk.KEY_F11:
            if self.get_window().get_state() & Gdk.WindowState.FULLSCREEN:
                self.unfullscreen()
            else:
                self.fullscreen()
            return True
        if key == Gdk.KEY_Escape:
            self.iconify()
            return True
        if key not in ARROWS:
            return False

        dy, dx = ARROWS[key]
        focused = self.get_focus()
        if focused in self._header_buttons:
            if dy > 0 and self._tiles:
                (self._last_tile or self._tiles[0]).grab_focus()
            elif dx:
                index = self._header_buttons.index(focused)
                self._header_buttons[max(0, min(index + dx, 1))].grab_focus()
        elif focused in self._tiles:
            row, column = divmod(self._tiles.index(focused), self._columns)
            if row == 0 and dy < 0:
                self._last_tile = focused
                self._gear.grab_focus()
            else:
                last_row = (len(self._tiles) - 1) // self._columns
                row = min(row + dy, last_row)
                column = max(0, min(column + dx, self._columns - 1))
                self._tiles[min(row * self._columns + column, len(self._tiles) - 1)].grab_focus()
        else:
            (self._tiles[0] if self._tiles else self._gear).grab_focus()
        return True

    def _launch_app(self, _button, app):
        if not self._locked:
            launch_from_launcher(self, app)

    def _set_locked(self, locked):
        self._locked = locked
        self._gear.set_sensitive(not locked)
        if locked:
            self.hide()
        else:
            self.open()

    def open(self):
        if self._locked:
            return
        self.show_all()
        if self.get_focus() is None:
            (self._tiles[0] if self._tiles else self._gear).grab_focus()
        self.present()
        # A D-Bus Open call has no Wayland input serial for GTK activation.
        if self._windows is not None:
            for window in self._windows.windows():
                if window.title == self.TITLE and not window.active:
                    self._windows.manage_window(window.window_id, "activate")
                    break

    def _on_destroy(self, *_args):
        if self._resize_source is not None:
            GLib.source_remove(self._resize_source)
        self._launcher_control.close()
        self._lock_watch.close()


def main(*, windowed=False):
    from lille import LilleProtection

    protection = LilleProtection()
    launcher = TVLauncher(windowed=windowed)
    launcher.connect("destroy", lambda *_: Gtk.main_quit())
    try:
        Gtk.main()
    finally:
        launcher.destroy()
        protection.close()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windowed", action="store_true", help="start with a decorated window")
    raise SystemExit(main(windowed=parser.parse_args().windowed))
