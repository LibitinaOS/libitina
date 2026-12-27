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

"""Desktop shell layout and interactions."""

import getpass
import os
from pathlib import Path
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, GtkLayerShell

from yui_i18n import translator
from backend import (
    ApplicationCatalog,
    WaylandWindowCollector,
    WindowInfo,
)
from control_center import StatusControls
from power_menu import create_power_menu
from launcher_control import LauncherControl
from lock_state import LockStateMonitor
from user_display import display_name
from settings import load_config, save_config
from velocity import get_choice
from shell_widgets import (
    ClockLabel, SystemTray, _fixed_icon_image, animate_window_from_edge, application_icon,
    attach_application_menu, close_animated_panel, launch_from_launcher, open_animated_panel,
    round_window_corners,
)

tr = translator("yuihirasawa")


class ApplicationLauncher(Gtk.Window, ApplicationCatalog):
    WIDTH = 340
    HEIGHT = 440

    def __init__(self):
        super().__init__(title="Applications")
        self.set_decorated(False)
        round_window_corners(self)
        self.set_resizable(False)
        self.connect("key-press-event", self._on_key_press)
        self.connect("delete-event", self._on_delete)

        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.LEFT, True)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.BOTTOM, True)
        # Leave the same gap as Control Center above the taskbar and screen edge.
        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, 8)
        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.BOTTOM, 8)
        GtkLayerShell.set_exclusive_zone(self, 0)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.ON_DEMAND)
        GtkLayerShell.set_namespace(self, "application-launcher")

        self.set_size_request(self.WIDTH, self.HEIGHT)
        self.add(self._build_content())
        animate_window_from_edge(self, GtkLayerShell.Edge.BOTTOM)

    def _build_content(self) -> Gtk.Widget:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        outer.get_style_context().add_class("launcher")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        user = Gtk.Label(label=display_name(getpass.getuser()), xalign=0)
        user.get_style_context().add_class("launcher-user")
        user.set_hexpand(True)
        header.pack_start(user, True, True, 0)

        power = Gtk.MenuButton()
        power.set_tooltip_text(tr("Power options"))
        power.add(Gtk.Image.new_from_icon_name("system-shutdown-symbolic", Gtk.IconSize.BUTTON))
        power.set_popup(self._power_menu())
        header.pack_end(power, False, False, 0)
        outer.pack_start(header, False, False, 0)

        separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        outer.pack_start(separator, False, False, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        app_list = Gtk.ListBox()
        app_list.set_selection_mode(Gtk.SelectionMode.NONE)
        app_list.get_style_context().add_class("application-list")
        for app in self._applications():
            app_list.add(self._app_row(app))
        scroller.add(app_list)
        outer.pack_start(scroller, True, True, 0)
        return outer

    def _app_row(self, app: Gio.DesktopAppInfo) -> Gtk.Widget:
        row = Gtk.ListBoxRow()
        button = Gtk.Button()
        button.get_style_context().add_class("application-button")
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        content.pack_start(application_icon(app, Gtk.IconSize.MENU), False, False, 0)
        content.pack_start(Gtk.Label(label=app.get_display_name(), xalign=0), True, True, 0)
        button.add(content)
        button.connect("clicked", self._launch_app, app)
        attach_application_menu(button, self, app, self._launch_app)
        row.add(button)
        return row

    def _launch_app(self, _button: Gtk.Button, app: Gio.DesktopAppInfo) -> None:
        launch_from_launcher(self, app, lambda: close_animated_panel(self))

    def _power_menu(self) -> Gtk.Menu:
        return create_power_menu(self, lambda: close_animated_panel(self))

    def _on_key_press(self, _window: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            close_animated_panel(self)
            return True
        return False

    def _on_delete(self, *_args) -> bool:
        close_animated_panel(self)
        return True

    def open(self) -> None:
        open_animated_panel(self)

    def toggle(self) -> None:
        if self.get_visible() and not getattr(self, "_shell_panel_closing", False):
            close_animated_panel(self)
        else:
            self.open()


class Taskbar(Gtk.Window, ApplicationCatalog):
    HEIGHT = 36
    ICON_SIZE = 32
    STATUS_ICON_SIZE = 20

    def __init__(self):
        super().__init__(title="Taskbar")
        self._screen_locked = True
        self.set_no_show_all(True)
        self.get_style_context().add_class("yui-taskbar")
        self._wayland = WaylandWindowCollector(workspaces=True)
        self._groups: dict[str, list[WindowInfo]] = {}
        self._buttons: dict[str, Gtk.Button] = {}
        self._desktop_icon_cache: dict[tuple[str, str], tuple[str, str]] = {}
        self._launcher = ApplicationLauncher()

        self.set_decorated(False)
        self.connect("destroy", lambda *_: Gtk.main_quit())

        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.TOP)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.LEFT, True)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.RIGHT, True)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.BOTTOM, True)
        GtkLayerShell.set_exclusive_zone(self, self.HEIGHT)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        GtkLayerShell.set_namespace(self, "wlroots-taskbar")

        self._install_css()
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._use_icons = get_choice("use_icons_desktop_yui") == "enabled"
        launch_button = Gtk.Button(label=tr("Launch"))
        if self._use_icons:
            self._set_button_icon(launch_button, "libitina/libitina.svg", tr("Launch"))
        launch_button.get_style_context().add_class("launch-button")
        launch_button.connect("clicked", lambda *_: self._launcher.toggle())
        bar.pack_start(launch_button, False, False, 0)
        workspace = self._workspace_button()
        bar.pack_start(workspace, False, False, 0)
        self._openwidgets_pane = None
        if get_choice("yui_integrate_openwidgets") == "enabled":
            widgets = Gtk.Button(label="OpWidg")
            widgets.set_tooltip_text(tr("OpenWidgets"))
            widgets.get_style_context().add_class("launch-button")
            if self._use_icons:
                icon = Path(__file__).resolve().parent.parent / "OpenWidgets" / "AppIcons" / "icon.svg"
                self._set_button_icon(widgets, icon, tr("OpenWidgets"), outline_in_dark=False)
            widgets.connect("clicked", self._toggle_openwidgets)
            self.connect("destroy", self._close_openwidgets)
            bar.pack_start(widgets, False, False, 0)
        self._task_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._task_box.set_hexpand(True)
        bar.pack_start(self._task_box, True, True, 0)
        status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=1)
        tray_area = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=1)
        self._tray = SystemTray()
        tray_area.pack_start(self._tray, False, False, 0)
        status_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._status_controls = StatusControls(self, self.STATUS_ICON_SIZE, bottom_right=True)
        self._launcher_control = LauncherControl(self._launcher, self._status_controls.toggle)
        self.connect("destroy", lambda *_: self._launcher_control.close())
        for kind in ("network", "bt", "audio", "pwr"):
            status_buttons.pack_start(self._status_controls.button(kind), False, False, 0)
        tray_area.pack_start(status_buttons, False, False, 0)
        status_box.pack_start(tray_area, False, False, 0)
        clock = ClockLabel()
        status_box.pack_start(clock, False, False, 0)
        bar.pack_end(status_box, False, False, 0)
        self.add(bar)
        self._setup_taskbar_preferences(workspace, tray_area, clock)

        # gtk-layer-shell's GTK 3 API sizes the surface from the widget's size
        # request.  resize(1, 1) forces it to discard the previous allocation;
        # the left/right anchors still make the compositor provide full width.
        self.set_size_request(-1, self.HEIGHT)
        self.resize(1, 1)
        GLib.timeout_add(100, self._refresh_tick)
        self._lock_watch = LockStateMonitor(self._set_screen_locked)
        self.connect("destroy", lambda *_: self._lock_watch.close())

    _TASKBAR_OPTIONS = {
        "taskbar_show_workspace": ("Show Workspace button", True),
        "taskbar_show_verity": ("Show Verity button", False),
        "taskbar_show_search": ("Show search button", False),
        "taskbar_show_tray": ("Show tray area", True),
        "taskbar_show_clock": ("Show clock", True),
    }

    def _setup_taskbar_preferences(self, workspace, tray_area, clock):
        self._taskbar_menu = None
        if get_choice("yui_rightclick_tb_menu") == "enabled":
            self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            self.connect("button-press-event", self._open_taskbar_menu)

        self._taskbar_widgets = {}
        if get_choice("yui_hide_tb_elements") == "enabled":
            self._taskbar_widgets = {
                "taskbar_show_workspace": workspace,
                "taskbar_show_tray": tray_area,
                "taskbar_show_clock": clock,
            }
            self._apply_taskbar_preferences(load_config())

    def _apply_taskbar_preferences(self, config):
        for key, widget in self._taskbar_widgets.items():
            # Keep hidden elements hidden across task refreshes and unlocks.
            hidden = config.get(key) is False
            widget.set_no_show_all(hidden)
            if hidden:
                widget.hide()
            else:
                widget.show_all()

    def _open_taskbar_menu(self, _widget, event):
        if event.button != Gdk.BUTTON_SECONDARY or self._screen_locked:
            return False
        config = load_config()
        menu = Gtk.Menu()
        self._taskbar_menu = menu
        for key, (label, default) in self._TASKBAR_OPTIONS.items():
            item = Gtk.CheckMenuItem(label=label)
            value = config.get(key)
            item.set_active(value if isinstance(value, bool) else default)
            item.connect("toggled", self._toggle_taskbar_option, key)
            menu.append(item)
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def _toggle_taskbar_option(self, item, key):
        config = load_config()
        config[key] = item.get_active()
        save_config(config)
        self._apply_taskbar_preferences(config)

    def _set_screen_locked(self, locked):
        self._screen_locked = locked
        self.set_no_show_all(locked)
        GtkLayerShell.set_exclusive_zone(self, 0 if locked else self.HEIGHT)
        if locked:
            self._close_openwidgets()
            if self._taskbar_menu is not None:
                self._taskbar_menu.popdown()
            self._workspace_picker.popdown()
            self.hide()
            self._launcher.hide()
        else:
            self.show_all()

    def _toggle_openwidgets(self, _button):
        if self._openwidgets_pane is not None:
            self._close_openwidgets()
            return
        script = Path(__file__).with_name("openwidgets_pane.py")
        try:
            pane = Gio.Subprocess.new(
                [sys.executable, str(script)], Gio.SubprocessFlags.STDIN_PIPE,
            )
        except GLib.Error as exc:
            print(f"Yui: could not start the OpenWidgets pane: {exc}", file=sys.stderr)
            return
        self._openwidgets_pane = pane
        pane.wait_async(None, self._openwidgets_exited)

    def _openwidgets_exited(self, pane, result, *_args):
        pane.wait_finish(result)
        self._openwidgets_pane = None

    def _close_openwidgets(self, *_args):
        if self._openwidgets_pane is not None:
            self._openwidgets_pane.get_stdin_pipe().close(None)

    def _set_button_icon(self, button, asset, name, *, invert_in_light=False, outline_in_dark=True):
        path = Path(__file__).resolve().parent / "assets" / "icons" / asset
        try:
            icon = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 28, 28, True)
        except GLib.Error:
            return  # Keep the original label if the SVG cannot be loaded.

        image = Gtk.Image.new_from_pixbuf(icon)
        button.remove(button.get_child())
        button.add(image)
        button.set_tooltip_text(name)
        button.get_accessible().set_name(name)
        button.get_style_context().add_class("taskbar-icon")
        if not invert_in_light and not outline_in_dark:
            return
        if invert_in_light:
            # Preserve the white overview icon's alpha when rendering it in black.
            pixels = bytearray(len(icon.get_pixels()))
            pixels[3::4] = icon.get_pixels()[3::4]
            light_icon = GdkPixbuf.Pixbuf.new_from_bytes(
                GLib.Bytes.new(bytes(pixels)), icon.get_colorspace(), True, 8,
                icon.get_width(), icon.get_height(), icon.get_rowstride(),
            )

        def update_icon(widget):
            context = widget.get_style_context()
            found, color = context.lookup_color("theme_bg_color")
            if not found:
                color = context.get_color(Gtk.StateFlags.NORMAL)
            brightness = 0.299 * color.red + 0.587 * color.green + 0.114 * color.blue
            light_theme = brightness > 0.5 if found else brightness < 0.5
            if invert_in_light:
                image.set_from_pixbuf(light_icon if light_theme else icon)
            elif light_theme:
                image.get_style_context().remove_class("logo-outline")
            else:
                image.get_style_context().add_class("logo-outline")

        button.connect("style-updated", update_icon)
        update_icon(button)

    def _workspace_button(self) -> Gtk.MenuButton:
        button = Gtk.MenuButton(label="WS")
        button.set_tooltip_text(tr("Workspaces"))
        if self._use_icons:
            self._set_button_icon(button, "convergance/overview.svg", tr("Workspaces"),
                                  invert_in_light=True)
        button.get_style_context().add_class("launch-button")

        self._workspace_picker = Gtk.Popover()
        self._workspace_picker.set_position(Gtk.PositionType.TOP)

        container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
            margin=6
        )

        wiplabel = Gtk.Label(label=tr("Work In Progress!"), xalign=0)
        container.pack_start(wiplabel, False, False, 0)

        choices = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=4
        )

        for number in range(1, 11):
            choice = Gtk.Button(label=str(number))
            choice.connect("clicked", self._switch_workspace, number)
            choices.pack_start(choice, False, False, 0)

        container.pack_start(choices, False, False, 0)

        self._workspace_picker.add(container)
        self._workspace_picker.connect(
            "show", self._update_workspace_choices, choices
        )

        container.show_all()
        button.set_popover(self._workspace_picker)

        return button

    # Todo: somehow tie this into the workspace popover so that unavailable workspaces are simply hidden
    def _update_workspace_choices(self, _popover, choices):
        for number, choice in enumerate(choices.get_children(), start=1):
            choice.set_sensitive(self._wayland.workspace_available(number))

    def _switch_workspace(self, _button, number):
        self._workspace_picker.popdown()
        self._wayland.switch_workspace(number)

    def _install_css(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(b"""
        window.yui-taskbar { font-size: 12px; }

        button.taskbar-button,
        button.launch-button.taskbar-icon {
            border-radius: 0;
            min-height: 28px;
            min-width: 44px;
            padding: 1px 0;
        }

        button.tray-button {
            background: transparent;
            border: 0;
            border-radius: 0;
            min-width: 32px;
            min-height: 32px;
            padding: 0 4px;
        }

        button.system-status-button {
            background: transparent;
            border: 0;
            border-radius: 0;
            min-width: 24px;
            min-height: 32px;
            padding: 0;
        }

        .clock {
            min-width: 48px;
            padding: 0 6px 0 1px;
            font-size: 16px;
        }

        button.launch-button {
            border-radius: 0;
            min-height: 28px;
            padding: 1px 16px;
            font-weight: bold;
        }

        image.logo-outline {
            -gtk-icon-shadow: -1px 0 white, 1px 0 white, 0 -1px white, 0 1px white;
        }

        .launcher {
            padding: 7px;
        }

        .launcher-user {
            font-size: 14px;
            font-weight: bold;
        }

        .application-list row {
            min-height: 0;
            padding: 0;
        }

        button.application-button {
            border: 0;
            border-radius: 0;
            min-height: 22px;
            padding: 1px 5px;
        }
        """)
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _refresh_tick(self) -> bool:
        groups: dict[str, list[WindowInfo]] = {}
        for window in self._wayland.windows():
            groups.setdefault(window.group_key, []).append(window)
        self._set_groups(groups)
        return True

    def _set_groups(self, groups: dict[str, list[WindowInfo]]) -> None:
        old, new = set(self._buttons), set(groups)
        for key in old - new:
            self._task_box.remove(self._buttons.pop(key))
        for key in new - old:
            button = Gtk.Button()
            button.get_style_context().add_class("taskbar-button")
            button.connect("clicked", self._on_clicked, key)
            button.connect("button-press-event", self._on_button_press, key)
            self._buttons[key] = button
            self._task_box.pack_start(button, False, False, 0)
        self._groups = groups
        for key, button in self._buttons.items():
            self._update_button(button, groups[key])
        if not self._screen_locked:
            self.show_all()

    def _update_button(self, button: Gtk.Button, windows: list[WindowInfo]) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        box.set_halign(Gtk.Align.CENTER)
        icon = self._window_icon_image(windows[0])
        if icon is not None:
            box.pack_start(icon, False, False, 0)
        old = button.get_child()
        if old is not None:
            button.remove(old)
        button.add(box)
        label = windows[0].title if len(windows) == 1 else f"{windows[0].app_id or windows[0].title} ({len(windows)})"
        button.set_tooltip_text("\n".join([label] + [w.title for w in windows if w.title != label]))
        style = button.get_style_context()
        (style.add_class if any(w.active for w in windows) else style.remove_class)("active")

    def _on_clicked(self, _button, key: str) -> None:
        windows = self._groups.get(key, [])
        if len(windows) == 1:
            self._wayland.manage_window(windows[0].window_id, "activate")
        elif windows:
            self._show_menu(windows, False)

    def _on_button_press(self, _button, event, key: str) -> bool:
        if event.button != Gdk.BUTTON_SECONDARY:
            return False
        self._show_menu(self._groups.get(key, []), True)
        return True

    def _show_menu(self, windows: list[WindowInfo], management: bool) -> None:
        menu = Gtk.Menu()
        for window in windows:
            title = Gtk.MenuItem(label=window.title)
            title.connect("activate", lambda _i, w=window: self._wayland.manage_window(w.window_id, "activate"))
            menu.append(title)
            if management:
                for label, action in (("Minimize", "minimize"), ("Restore", "restore"),
                                      ("Maximize", "maximize"), ("Unmaximize", "unmaximize"), ("Close", "close")):
                    item = Gtk.MenuItem(label=f"  {label}")
                    item.connect("activate", lambda _i, w=window, a=action: self._wayland.manage_window(w.window_id, a))
                    menu.append(item)
                menu.append(Gtk.SeparatorMenuItem())
        menu.show_all()
        menu.popup_at_pointer(None)

    def _window_icon_image(self, window: WindowInfo):
        kind, value = self._desktop_icon_spec(window.app_id, window.title)
        if kind == "path":
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(value, self.ICON_SIZE, self.ICON_SIZE, True)
                return _fixed_icon_image(pixbuf, self.ICON_SIZE)
            except Exception:
                pass
        elif kind == "theme":
            try:
                pixbuf = Gtk.IconTheme.get_default().load_icon(value, self.ICON_SIZE, Gtk.IconLookupFlags.FORCE_SIZE)
                return _fixed_icon_image(pixbuf, self.ICON_SIZE)
            except Exception:
                pass
        try:
            pixbuf = Gtk.IconTheme.get_default().load_icon(
                "application-x-executable",
                self.ICON_SIZE,
                Gtk.IconLookupFlags.FORCE_SIZE,
            )
            return _fixed_icon_image(pixbuf, self.ICON_SIZE)
        except Exception:
            image = Gtk.Image()
            image.set_size_request(self.ICON_SIZE, self.ICON_SIZE)
            return image


def main() -> int:
    from wallpaper import DesktopWallpaper
    from lille import LilleProtection

    os.environ["YUI_INTERFACE"] = "desktop"
    protection = LilleProtection()
    wallpaper = DesktopWallpaper(panel_height=Taskbar.HEIGHT)
    taskbar = Taskbar()
    taskbar.show_all()
    try:
        Gtk.main()
    finally:
        protection.close()
        wallpaper.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
