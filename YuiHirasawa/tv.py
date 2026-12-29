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
import os
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, GtkLayerShell, Pango

from backend import ApplicationCatalog, WaylandWindowCollector
from control_center import StatusControls
from launcher_control import LauncherControl
from lock_state import LockStateMonitor
from power_menu import create_power_menu
from settings import load_config
from shell_widgets import (
    ClockLabel, application_icon, attach_application_menu, launch_from_launcher,
    running_window_icon, running_window_menu,
)
from wallpaper import Wallpaper
from tv_screensaver import ScreenSaver


CSS = b"""
.yui-tv-content label,
.yui-tv-content scale value {
    text-shadow: 0 0 3px rgba(0, 0, 0, 0.8), 0 1px 2px rgba(0, 0, 0, 0.65);
}
.yui-tv-content button.yui-tv-nav.flat image,
.yui-tv-content .yui-quick-levels image,
.yui-tv-content frame.yui-quick-tile image {
    -gtk-icon-shadow: 0 0 3px rgba(0, 0, 0, 0.8), 0 1px 2px rgba(0, 0, 0, 0.65);
}
.yui-tv-brand { font-size: 32px; font-weight: bold; }
.yui-tv-brand.medium { font-family: "Inclusive Sans"; font-weight: 500; }
.yui-tv-header .clock { font-size: 19px; }
.yui-tv-heading, .yui-tv-count { font-size: 17px; }
.yui-tv-content button.yui-tv-button {
    border-radius: 3px;
    font-size: 19px;
}
.yui-tv-content button.yui-tv-nav { padding: 9px 14px; }
.yui-tv-content button.yui-tv-options {
    background: transparent;
    border-color: transparent;
    box-shadow: none;
}
.yui-tv-content button.yui-tv-tile { padding: 0; }
.yui-tv-content button.yui-tv-running { padding: 9px 12px; }
.yui-tv-running .dim-label { font-size: 14px; }
.yui-tv-tile label {
    font-size: 16px;
    padding: 7px 12px;
}
.yui-tv-content button.yui-tv-button:focus {
    outline-style: solid;
    outline-width: 3px;
    outline-offset: -5px;
}
"""
ARROWS = {
    Gdk.KEY_Left: (0, -1), Gdk.KEY_Right: (0, 1),
    Gdk.KEY_Up: (-1, 0), Gdk.KEY_Down: (1, 0),
    Gdk.KEY_KP_Left: (0, -1), Gdk.KEY_KP_Right: (0, 1),
    Gdk.KEY_KP_Up: (-1, 0), Gdk.KEY_KP_Down: (1, 0),
}
BACK_KEYS = (Gdk.KEY_Escape, Gdk.KEY_BackSpace, Gdk.KEY_Back)
OPTIONS_KEYS = (Gdk.KEY_asterisk, Gdk.KEY_KP_Multiply, Gdk.KEY_Menu)
SELECT_KEYS = (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
SELECT_HOLD_USEC = 500_000


NANA_OVERRIDES = Path(__file__).resolve().parent / "assets/icons/nana_overrides"


def _wordmark(config):
    mode = config["nana_wordmark"]
    if mode == "libitina":
        return "LibitinaOS", True
    text = config["nana_custom_text"].strip()
    if mode in ("custom", "custom_medium") and text:
        return text, mode == "custom_medium"
    return "Nana", False


def _nana_banner(app):
    declared = app.get_string("X-LibitinaOS-NanaIcon")
    paths = [Path(declared)] if declared else []
    desktop_id = app.get_id()
    if desktop_id and Path(desktop_id).name == desktop_id:
        paths.append(NANA_OVERRIDES / f"{desktop_id}.png")
    for path in paths:
        try:
            if path.is_absolute() and path.is_file():
                return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 1024, 768, True)
        except (GLib.Error, OSError):
            continue
    return None


def _draw_banner(area, cr, banner):
    width, height = area.get_allocated_width(), area.get_allocated_height()
    scale = min(width / banner.get_width(), height / banner.get_height())
    cr.translate((width - banner.get_width() * scale) / 2,
                 (height - banner.get_height() * scale) / 2)
    cr.scale(scale, scale)
    Gdk.cairo_set_source_pixbuf(cr, banner, 0, 0)
    cr.paint()


class TVLauncher(Gtk.Window, ApplicationCatalog):
    TITLE = "Nana"
    MAX_COLUMNS = 3
    TILE_WIDTH = 160
    SPACING = 13

    def __init__(self, *, windowed=False):
        super().__init__(title=self.TITLE)
        self.set_default_size(1280, 720)
        self.set_decorated(windowed)
        self._locked = True
        self._columns = 0
        self._tile_height = 0
        self._layout_width = 0
        self._resize_source = None
        self._spacer = Gtk.Box()
        self._last_tile = None
        self._windows = WaylandWindowCollector() if GtkLayerShell.is_supported() else None
        self._desktop_icon_cache = {}
        self._running_windows = {}
        self._running_buttons = {}
        self._last_running = None
        self._held_window = None
        self._running_menu = None

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        screen = self.get_screen()
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.connect("destroy", lambda *_: Gtk.StyleContext.remove_provider_for_screen(screen, provider))

        overlay = Gtk.Overlay()
        overlay.add(Wallpaper())
        self.add(overlay)
        self._frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=26)
        self._frame.get_style_context().add_class("yui-tv-content")
        overlay.add_overlay(self._frame)

        header = Gtk.Box(spacing=18)
        header.get_style_context().add_class("yui-tv-header")
        config = load_config()
        text, medium = _wordmark(config)
        brand = Gtk.Label(label=text, xalign=0, single_line_mode=True, ellipsize=Pango.EllipsizeMode.END)
        if medium:
            brand.get_style_context().add_class("medium")
        brand.get_style_context().add_class("yui-tv-brand")
        header.pack_start(brand, True, True, 0)
        header.pack_start(ClockLabel(), False, False, 0)
        self._options = Gtk.Button(label="Options  ✱", tooltip_text="Application options (*)")
        self._options.get_style_context().add_class("yui-tv-button")
        self._options.get_style_context().add_class("yui-tv-options")
        self._options.connect("clicked", self._show_options)
        self._frame.pack_start(header, False, False, 0)

        self._body = Gtk.Box(spacing=32)
        self._frame.pack_start(self._body, True, True, 0)
        self._rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5, margin_top=30)
        self._body.pack_start(self._rail, False, False, 0)
        self._pages = Gtk.Stack(homogeneous=False)
        self._body.pack_start(self._pages, True, True, 0)
        apps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._pages.add_named(apps, "home")

        self._home = Gtk.Button()
        self._home.connect("clicked", lambda *_: self._focus_apps())
        self._running = Gtk.Button()
        self._running.connect("clicked", lambda *_: self._focus_running())
        running_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        title = Gtk.Label(label="Running", xalign=0)
        title.get_style_context().add_class("yui-tv-heading")
        running_page.pack_start(title, False, False, 0)
        self._running_empty = Gtk.Label(label="No running apps", xalign=0)
        self._running_empty.set_no_show_all(True)
        self._running_empty.show()
        running_page.pack_start(self._running_empty, False, False, 0)
        running_scroll = Gtk.ScrolledWindow()
        running_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        running_scroll.set_can_focus(False)
        self._running_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self._running_rows.set_focus_vadjustment(running_scroll.get_vadjustment())
        self._running_rows.set_valign(Gtk.Align.START)
        running_scroll.add(self._running_rows)
        running_page.pack_start(running_scroll, True, True, 0)
        self._pages.add_named(running_page, "running")

        self._status_controls = StatusControls(self, 24)
        self._floating_controls = StatusControls(self, 24, top_right=True)
        self._gear = Gtk.Button(sensitive=False)
        self._gear.connect("clicked", lambda *_: self._focus_controls())
        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        title = Gtk.Label(label="Control Center", xalign=0)
        notice = Gtk.Label(label="Control Center currently does not support key-based control, you need a mouse!", xalign=0)
        title.get_style_context().add_class("yui-tv-heading")
        controls.pack_start(title, False, False, 0)
        controls.pack_start(notice, False, False, 0)
        self._controls = self._status_controls.embed()
        self._controls.set_can_focus(False)
        controls.pack_start(self._controls, True, True, 0)
        self._pages.add_named(controls, "controls")
        self._power = Gtk.MenuButton(sensitive=False)
        self._rail_buttons = (self._home, self._running, self._gear, self._power)
        for button, name, icon in (
            (self._home, "Home", "go-home-symbolic"),
            (self._running, "Running", "view-list-symbolic"),
            (self._gear, "Control Center", "emblem-system-symbolic"),
            (self._power, "Power", "system-shutdown-symbolic"),
        ):
            style = button.get_style_context()
            style.add_class("yui-tv-button")
            style.add_class("yui-tv-nav")
            style.add_class(Gtk.STYLE_CLASS_FLAT)
            row = Gtk.Box(spacing=10)
            row.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON), False, False, 0)
            row.pack_start(Gtk.Label(label=name, xalign=0), True, True, 0)
            button.add(row)
            button.get_accessible().set_name(name)
            self._rail.pack_start(button, False, False, 0)
        self._power.set_popup(create_power_menu(self, lambda: None))

        summary = Gtk.Box(spacing=12)
        self._heading = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self._heading.get_style_context().add_class("yui-tv-heading")
        summary.pack_start(self._heading, True, True, 0)
        self._count = Gtk.Label()
        self._count.get_style_context().add_class("yui-tv-count")
        summary.pack_start(self._count, False, False, 0)
        apps.pack_start(summary, False, False, 0)

        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.EXTERNAL)
        self._scroll.set_can_focus(False)
        apps.pack_start(self._scroll, True, True, 0)
        self._grid = Gtk.Grid(column_spacing=self.SPACING, row_spacing=self.SPACING,
                              column_homogeneous=True, valign=Gtk.Align.START)
        self._grid.set_focus_vadjustment(self._scroll.get_vadjustment())
        self._scroll.add(self._grid)
        self._scroll.get_child().set_shadow_type(Gtk.ShadowType.NONE)
        self._banners_only = config["nana_banners_only"]
        self._tiles = self._app_tiles()
        self._layout_tiles(self.MAX_COLUMNS)
        self._options.set_sensitive(bool(self._tiles))
        self._watch_applications(self._reload_apps)
        header.pack_start(self._options, False, False, 0)
        self.set_focus(self._home)
        self._update_selection(self, self._home)
        self.connect("set-focus", self._update_selection)
        self._scroll.connect("size-allocate", self._on_resize)
        self.connect("size-allocate", self._on_resize)

        self.connect("key-press-event", self._on_key_press)
        self.connect("key-release-event", self._on_key_release)
        self.connect("focus-out-event", self._clear_running_hold)
        self.connect("destroy", self._on_destroy)
        if not windowed:
            self.fullscreen()
        self._launcher_control = LauncherControl(self, self._floating_controls.toggle)
        self._running_timer = GLib.timeout_add(250, self._refresh_running_if_visible)
        self._screensaver = ScreenSaver()
        self._lock_watch = LockStateMonitor(self._set_locked)

    def _reload_apps(self):
        self._desktop_icon_cache.clear()
        if self.get_focus() in self._tiles:
            self._home.grab_focus()
        for tile in self._tiles:
            tile.destroy()
        self._tiles = self._app_tiles()
        columns, self._columns = self._columns, 0
        self._layout_tiles(columns)
        self._options.set_sensitive(bool(self._tiles))

    def _app_tiles(self):
        tiles = []
        for app in self._applications():
            banner = _nana_banner(app)
            if banner is not None or not self._banners_only:
                tiles.append(self._app_tile(app, banner))
        return tiles

    def _app_tile(self, app, banner):
        tile = Gtk.Button(tooltip_text=app.get_display_name())
        tile.get_accessible().set_name(app.get_display_name())
        tile.get_style_context().add_class("yui-tv-button")
        tile.get_style_context().add_class("yui-tv-tile")
        if banner is not None:
            content = Gtk.DrawingArea()
            content.connect("draw", _draw_banner, banner)
        else:
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            icon = application_icon(app, Gtk.IconSize.DIALOG)
            icon.set_pixel_size(56)
            content.pack_start(icon, True, True, 0)
            content.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
            label = Gtk.Label(label=app.get_display_name(), ellipsize=Pango.EllipsizeMode.END)
            content.pack_start(label, False, False, 0)
        tile.add(content)
        tile.connect("clicked", self._launch_app, app)
        attach_application_menu(tile, self, app, self._launch_app)
        return tile

    def _update_selection(self, _window, focused):
        if focused == self._home:
            self._select_page("home")
        elif focused == self._running:
            self._select_page("running")
        elif focused == self._gear:
            self._select_page("controls")
        elif focused in self._running_buttons.values():
            self._last_running = next(key for key, button in self._running_buttons.items() if focused == button)
        total = len(self._tiles)
        if focused in self._tiles:
            self._last_tile = focused
            self._heading.set_text(focused.get_tooltip_text())
            self._count.set_text(f"{self._tiles.index(focused) + 1} of {total}")
        else:
            empty = "No apps with banners" if self._banners_only else "No apps installed"
            self._heading.set_text("Apps" if total else empty)
            self._count.set_text(f"{total} {'app' if total == 1 else 'apps'}" if total else "")

    def _focus_apps(self):
        self._select_page("home")
        if self._tiles:
            (self._last_tile or self._tiles[0]).grab_focus()

    def _select_page(self, name):
        if name == "running":
            self._refresh_running()
        self._pages.set_visible_child_name(name)
        for page, button in (("home", self._home), ("running", self._running), ("controls", self._gear)):
            style = button.get_style_context()
            if page == name:
                style.remove_class(Gtk.STYLE_CLASS_FLAT)
            else:
                style.add_class(Gtk.STYLE_CLASS_FLAT)
        self._options.set_sensitive((name == "home" and bool(self._tiles)) or
                                    (name == "running" and bool(self._running_buttons)))

    def _refresh_running_if_visible(self):
        if self.get_visible() and self._pages.get_visible_child_name() == "running":
            self._refresh_running()
        return GLib.SOURCE_CONTINUE

    def _refresh_running(self):
        windows = sorted(
            (window for window in self._windows.windows() if window.title != self.TITLE)
            if self._windows is not None else (),
            key=lambda window: ((window.app_id or window.title).casefold(), window.title.casefold(), window.key),
        )
        current = {window.key: window for window in windows}
        if list(current.items()) == list(self._running_windows.items()):
            self._running_empty.set_visible(not current)
            return
        focused = self.get_focus()
        restore_focus = focused is not None and focused in self._running_buttons.values()
        position = list(self._running_buttons).index(self._last_running) if self._last_running in self._running_buttons else 0
        self._running_windows = current
        for key in list(self._running_buttons):
            if key not in current:
                self._running_buttons.pop(key).destroy()
        for index, window in enumerate(windows):
            button = self._running_buttons.get(window.key)
            if button is None:
                button = Gtk.Button()
                button.get_style_context().add_class("yui-tv-button")
                button.get_style_context().add_class("yui-tv-running")
                button.connect("clicked", lambda _button, key=window.key: self._manage_running(key, "activate"))
                self._running_rows.pack_start(button, False, False, 0)
                self._running_buttons[window.key] = button
            signature = (window.title, window.app_id)
            if getattr(button, "_window_signature", None) != signature:
                if button.get_child():
                    button.get_child().destroy()
                row = Gtk.Box(spacing=12)
                kind, value = self._desktop_icon_spec(window.app_id, window.title)
                row.pack_start(running_window_icon(kind, value, 32), False, False, 0)
                text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                text.pack_start(Gtk.Label(label=window.title, xalign=0, ellipsize=Pango.EllipsizeMode.END),
                                False, False, 0)
                if window.app_id:
                    app = Gtk.Label(label=window.app_id, xalign=0, ellipsize=Pango.EllipsizeMode.END)
                    app.get_style_context().add_class("dim-label")
                    text.pack_start(app, False, False, 0)
                row.pack_start(text, True, True, 0)
                button.add(row)
                button.get_accessible().set_name(window.title)
                button._window_signature = signature
                button.show_all()
            self._running_rows.reorder_child(button, index)
        self._running_buttons = {key: self._running_buttons[key] for key in current}
        keys = list(current)
        if self._last_running not in current:
            self._last_running = keys[min(position, len(keys) - 1)] if keys else None
        if restore_focus:
            self._running_buttons.get(self._last_running, self._running).grab_focus()
        self._running_empty.set_visible(not current)
        if self._pages.get_visible_child_name() == "running":
            self._options.set_sensitive(bool(current))

    def _focus_running(self):
        self._select_page("running")
        if self._last_running in self._running_buttons:
            self._running_buttons[self._last_running].grab_focus()

    def _manage_running(self, key, action):
        window = self._running_windows.get(key)
        if not self._locked and window and self._windows.manage_window(window.window_id, action):
            if action == "activate":
                self.iconify()

    def _show_running_options(self, key, event=None):
        window = self._running_windows.get(key)
        if not window or self._locked:
            return False
        button = self._running_buttons[key]
        menu = running_window_menu(window, lambda _id, action: self._manage_running(key, action))
        self._running_menu = menu
        menu.connect("deactivate", self._close_running_options, button)
        menu.popup_at_widget(button, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, event)
        menu.select_first(True)
        return True

    def _close_running_options(self, menu, button):
        self._running_menu = None
        if button.get_mapped():
            button.grab_focus()
        GLib.idle_add(menu.destroy)

    def _focus_controls(self):
        self._select_page("controls")
        self._controls.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def _show_options(self, *_):
        if self._locked or not self._options.get_sensitive():
            return False
        if self._pages.get_visible_child_name() == "running":
            return self._show_running_options(self._last_running)
        tile = self._last_tile or self._tiles[0]
        tile.grab_focus()
        return tile.emit("popup-menu")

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
        window_width = self.get_allocated_width()
        if window_width != self._layout_width:
            self._layout_width = window_width
            inset = min(180, max(22, window_width * 8 // 100))
            self._frame.set_margin_start(inset)
            self._frame.set_margin_end(inset)
            self._frame.set_margin_top(max(24, inset // 2))
            rail_width = max(0, (window_width - 2 * inset) * 33 // 100)
            self._rail.set_size_request(rail_width, -1)
        viewport = self._scroll.get_child()
        width = viewport.get_allocated_width()
        columns = max(1, min(self.MAX_COLUMNS, (width + self.SPACING) // (self.TILE_WIDTH + self.SPACING)))
        self._layout_tiles(columns)
        tile_width = (width - (columns - 1) * self.SPACING) // columns
        height = max(108, min(340, tile_width * 3 // 4))
        if height != self._tile_height:
            self._tile_height = height
            for tile in self._tiles:
                tile.set_size_request(-1, height)
        return GLib.SOURCE_REMOVE

    def _on_key_press(self, _window, event):
        key = event.keyval
        if self._running_menu is not None:
            return False
        if key == Gdk.KEY_F11:
            if self.get_window().get_state() & Gdk.WindowState.FULLSCREEN:
                self.unfullscreen()
            else:
                self.fullscreen()
            return True
        focused = self.get_focus()
        if key in BACK_KEYS:
            self._held_window = None
            if focused == self._home:
                self.iconify()
            elif focused in self._running_buttons.values():
                self._running.grab_focus()
            else:
                self._home.grab_focus()
            return True
        if key in (Gdk.KEY_Home, Gdk.KEY_KP_Home):
            self._home.grab_focus()
            return True
        if key in OPTIONS_KEYS:
            if focused in self._running_buttons.values():
                return self._show_running_options(self._last_running, event)
            return self._show_options()
        if key in SELECT_KEYS:
            if focused in self._running_buttons.values():
                if self._held_window is None:
                    self._held_window = (key, self._last_running, GLib.get_monotonic_time())
                return True
            if focused in self._tiles or focused in (self._home, self._running, self._gear):
                focused.clicked()
                return True
        if key not in ARROWS:
            return False

        self._held_window = None
        dy, dx = ARROWS[key]
        if focused in self._rail_buttons:
            if dx > 0:
                if focused == self._running:
                    self._focus_running()
                elif focused == self._gear:
                    self._focus_controls()
                elif focused == self._home:
                    self._focus_apps()
            elif dy:
                index = self._rail_buttons.index(focused) + dy
                if 0 <= index < len(self._rail_buttons):
                    self._rail_buttons[index].grab_focus()
        elif focused in self._tiles:
            index = self._tiles.index(focused)
            row, column = divmod(index, self._columns)
            if row == 0 and dy < 0:
                self._options.grab_focus()
            elif column == 0 and dx < 0:
                self._home.grab_focus()
            elif dx and column + dx < self._columns and index + dx < len(self._tiles):
                self._tiles[index + dx].grab_focus()
            elif dy and 0 <= row + dy <= (len(self._tiles) - 1) // self._columns:
                self._tiles[min(index + dy * self._columns, len(self._tiles) - 1)].grab_focus()
        elif focused in self._running_buttons.values():
            buttons = list(self._running_buttons.values())
            index = buttons.index(focused)
            if dx < 0:
                self._running.grab_focus()
            elif dy < 0 and index == 0:
                self._options.grab_focus()
            elif dy and 0 <= index + dy < len(buttons):
                buttons[index + dy].grab_focus()
        elif focused == self._options:
            if dy > 0:
                if self._pages.get_visible_child_name() == "running":
                    self._focus_running()
                else:
                    self._focus_apps()
            elif dx < 0:
                (self._running if self._pages.get_visible_child_name() == "running" else self._home).grab_focus()
        elif focused is not None and focused.is_ancestor(self._controls):
            return False
        else:
            self._home.grab_focus()
        return True

    def _on_key_release(self, _window, event):
        if self._held_window is None or event.keyval != self._held_window[0]:
            return False
        _, key, started = self._held_window
        self._held_window = None
        if self._running_buttons.get(key) is self.get_focus() and key in self._running_buttons:
            if GLib.get_monotonic_time() - started >= SELECT_HOLD_USEC:
                self._show_running_options(key, event)
            else:
                self._manage_running(key, "activate")
        return True

    def _clear_running_hold(self, *_):
        self._held_window = None
        return False

    def _launch_app(self, _button, app):
        if not self._locked:
            launch_from_launcher(self, app)

    def _set_locked(self, locked):
        self._locked = locked
        self._screensaver.set_locked(locked)
        self._gear.set_sensitive(not locked)
        self._power.set_sensitive(not locked)
        if locked:
            self._clear_running_hold()
            if self._running_menu:
                self._running_menu.popdown()
            self.hide()
        else:
            self.open()

    def open(self):
        if self._locked:
            return
        self.show_all()
        if self.get_focus() is None:
            self._home.grab_focus()
        self.present()
        # A D-Bus Open call has no Wayland input serial for GTK activation.
        if self._windows is not None:
            for window in self._windows.windows():
                if window.title == self.TITLE and not window.active:
                    self._windows.manage_window(window.window_id, "activate")
                    break

    def _on_destroy(self, *_args):
        GLib.source_remove(self._running_timer)
        if self._resize_source is not None:
            GLib.source_remove(self._resize_source)
        self._launcher_control.close()
        self._screensaver.close()
        self._lock_watch.close()


def main(*, windowed=False):
    from lille import LilleProtection

    os.environ["YUI_INTERFACE"] = "tv"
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
