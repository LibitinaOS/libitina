#!/usr/bin/env python3
# Yui Settings - system settings for the Yui shell.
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

"""Standalone settings application for Yui."""

from __future__ import annotations

import json
import platform
import re
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Handy", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Handy, Pango

from settings_i18n import tr
from service_page import PreferencesPage, action_row, choice_row, field, group, switch_row
import gtk4_appearance
from gtk4_appearance import (
    DELETESCAPE_THEME, DELETESCAPE_DARK_THEME, DELETESCAPE_THEMES,
    DEFAULT_ACCENT, GENERATED_THEME_HEADER, MANAGED_COLOR_RULE,
)
from display_page import DisplayPage
from bluetooth_page import BluetoothPage
from network_pages import CellularPage, NetworkPage, WifiPage
from system_pages import AccessibilityPage, AudioPage, DateTimePage, PowerPage
from machine_info import machine_details
from legal import add_legal_section
from settings import (
    load_config, set_shell, set_software_rendering_apps, set_wallpaper_enabled,
    wallpaper_enabled, set_wallpaper,
    save_config, LAUNCHER_LAYOUTS, MOBILE_LAYOUT_DEFAULTS, SHELL_OPTIONS,
)
from velocity import get_choice



INTERFACE_SCHEMA = "org.gnome.desktop.interface"
COLOR_SCHEME_KEY = "color-scheme"
GTK_THEME_KEY = "gtk-theme"
ADWAITA_THEME = "Adwaita"
ADWAITA_DARK_THEME = "Adwaita-dark"
THEME_VARIANTS = (
    (ADWAITA_THEME, ADWAITA_DARK_THEME),
    (DELETESCAPE_THEME, DELETESCAPE_DARK_THEME),
)
GTK4_APPEARANCE_OPTIONS = (
    ("full", tr("Full Deletescape UI")),
    ("accent", tr("Custom accent only")),
    ("off", tr("Off")),
)
PALETTE_COLORS = {
    "bg": tr("Background"),
    "panel": tr("Panel"),
    "panel2": tr("Secondary panel"),
    "fg": tr("Foreground"),
    "muted": tr("Muted text"),
    "progress": tr("Progress track"),
    "divider": tr("Divider"),
    "accent": tr("Accent"),
    "error_color": tr("Error"),
    "warning_color": tr("Warning"),
    "success_color": tr("Success"),
}
COLOR_DECLARATION_OR_COMMENT = re.compile(
    rb"^(?P<indent>[ \t]*)(?P<declaration>@define-color[ \t]+"
    rb"(?P<name>[a-z0-9_]+)[ \t]+[^;\r\n]+;)"
    rb"|/\*.*?\*/",
    re.MULTILINE | re.DOTALL,
)
THEME_COLOR_RULE = re.compile(r"^@define-color ([a-z0-9_]+) ([^;]+);$", re.MULTILINE)
WM_SCHEMA = "org.gnome.desktop.wm.preferences"
BUTTON_LAYOUT_KEY = "button-layout"
VISIBLE_BUTTON_LAYOUT = "appmenu:minimize,maximize,close"
HIDDEN_BUTTON_LAYOUT = "appmenu:"


def interface_settings() -> Gio.Settings | None:
    """Return interface settings when the desktop supports theme settings."""
    source = Gio.SettingsSchemaSource.get_default()
    if source is None:
        return None
    schema = source.lookup(INTERFACE_SCHEMA, True)
    if schema is None or not (
        schema.has_key(COLOR_SCHEME_KEY) or schema.has_key(GTK_THEME_KEY)
    ):
        return None
    return Gio.Settings.new_full(schema, None, None)


def setting_has_key(settings: Gio.Settings, key: str) -> bool:
    return settings.get_property("settings-schema").has_key(key)


def window_button_settings() -> Gio.Settings | None:
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup(WM_SCHEMA, True) if source is not None else None
    if schema is None or not schema.has_key(BUTTON_LAYOUT_KEY):
        return None
    return Gio.Settings.new_full(schema, None, None)


def set_window_button_fix(settings: Gio.Settings, enabled: bool) -> None:
    """Show window controls or hide them using Phosh's button layout."""
    if not settings.is_writable(BUTTON_LAYOUT_KEY):
        raise OSError(tr("The window-button layout is locked by your administrator."))
    layout = VISIBLE_BUTTON_LAYOUT if enabled else HIDDEN_BUTTON_LAYOUT
    if not settings.set_string(BUTTON_LAYOUT_KEY, layout):
        raise OSError("Could not change the window-button layout.")
    Gio.Settings.sync()


def dark_mode_enabled(settings: Gio.Settings) -> bool:
    """Account for both the preference and a manually selected dark theme."""
    prefers_dark = (
        setting_has_key(settings, COLOR_SCHEME_KEY)
        and settings.get_string(COLOR_SCHEME_KEY) == "prefer-dark"
    )
    if prefers_dark or not setting_has_key(settings, GTK_THEME_KEY):
        return prefers_dark
    theme = canonical_gtk_theme(settings.get_string(GTK_THEME_KEY)).casefold()
    return any(theme == dark.casefold() for _, dark in THEME_VARIANTS)


def canonical_gtk_theme(theme: str) -> str:
    for original, alias in zip(DELETESCAPE_THEMES, gtk4_appearance.GTK3_THEMES):
        if theme.casefold() in (original.casefold(), alias.casefold()):
            return original
    return theme


def save_gtk_theme(toolkit: str, theme: str, dark: bool) -> None:
    """Set the GTK fallback used in sessions without a settings daemon."""
    path = Path(GLib.get_user_config_dir()) / toolkit / "settings.ini"
    config = GLib.KeyFile()
    if path.exists():
        config.load_from_file(
            str(path), GLib.KeyFileFlags.KEEP_COMMENTS | GLib.KeyFileFlags.KEEP_TRANSLATIONS
        )
    config.set_string("Settings", "gtk-theme-name", theme)
    config.set_boolean("Settings", "gtk-application-prefer-dark-theme", dark)
    path.parent.mkdir(parents=True, exist_ok=True)
    config.save_to_file(str(path))


def gtk3_user_stylesheet() -> Path:
    return Path(GLib.get_user_config_dir()) / "gtk-3.0" / "gtk.css"


def save_gtk4_theme(mode: str, dark: bool, palette: dict[str, str]) -> None:
    theme = DELETESCAPE_DARK_THEME if dark else DELETESCAPE_THEME
    if mode != "full":
        theme = ADWAITA_DARK_THEME if dark else ADWAITA_THEME
    settings_path = gtk4_appearance.config_path().with_name("settings.ini")
    previous = settings_path.read_bytes() if settings_path.exists() else None
    save_gtk_theme("gtk-4.0", theme, dark)
    try:
        gtk4_appearance.save_profile(mode, dark, palette)
    except (OSError, GLib.Error):
        if previous is None:
            settings_path.unlink(missing_ok=True)
        else:
            GLib.file_set_contents(str(settings_path), previous)
        raise


def update_palette_overrides(colors: dict[str, str] | None = None, *, dark: bool = False) -> set[str]:
    """Save palette overrides together or comment out all active palette overrides."""
    mode, palette = gtk4_appearance.load_profile()
    changed = update_palette_stylesheet(gtk3_user_stylesheet(), colors)
    if mode is None:
        return changed | update_palette_stylesheet(gtk4_appearance.config_path(), colors)
    gtk4_appearance.save_profile(mode, dark, palette | colors if colors is not None else {})
    return changed | (set(palette) if colors is None else set(colors))


def update_palette_stylesheet(path: Path, colors: dict[str, str] | None) -> set[str]:
    linked = path.is_symlink()
    if linked and colors is None:
        return set()

    stylesheet = Gio.File.new_for_path(str(path))
    try:
        _, css, etag = stylesheet.load_contents(None)
    except GLib.Error as exc:
        if not exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_FOUND):
            raise
        css, etag = b"", None

    flags = Gio.FileCreateFlags.NONE
    if linked:
        # Import at the original path so the theme's relative asset URLs still resolve.
        css = f'@import url("{path.resolve(strict=True).as_uri()}");\n'.encode("ascii")
        flags = Gio.FileCreateFlags.REPLACE_DESTINATION

    changed = set()
    if colors is None:
        generated_theme = css.startswith(GENERATED_THEME_HEADER)

        def comment_override(match: re.Match[bytes]) -> bytes:
            if match["name"] is None or match["name"].decode("ascii") not in PALETTE_COLORS:
                return match[0]
            if generated_theme and not MANAGED_COLOR_RULE.match(css, match.start()):
                return match[0]
            # Strip comment delimiters inside the value before enclosing the declaration.
            declaration = re.sub(rb"/\*.*?\*/", b" ", match["declaration"])
            if b"/*" in declaration or b"*/" in declaration:
                return match[0]
            changed.add(match["name"].decode("ascii"))
            return match["indent"] + b"/* " + declaration + b" */"

        updated = COLOR_DECLARATION_OR_COMMENT.sub(comment_override, css)
    else:
        names = {name.encode("ascii") for name in colors}
        updated = MANAGED_COLOR_RULE.sub(
            lambda match: b"" if match["name"] in names else match[0], css
        )
        if updated and not updated.endswith(b"\n"):
            updated += b"\n"
        updated += "".join(
            f"@define-color {name} {value}; /* Yui Settings */\n"
            for name, value in colors.items()
        ).encode("ascii")
        changed.update(colors)
    if updated == css:
        return set()
    path.parent.mkdir(parents=True, exist_ok=True)
    stylesheet.replace_contents(updated, etag, False, flags, None)
    return changed


def read_palette_file(path: Path) -> dict[str, str]:
    colors = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(colors, dict) or not colors:
        raise ValueError("The file must contain a JSON object with at least one theme color.")
    for name, value in colors.items():
        if name not in PALETTE_COLORS:
            raise ValueError(f"Unknown theme color: {name}")
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            raise ValueError(f"The color {name} must use #RRGGBB format.")
    return {name: value.upper() for name, value in colors.items()}


def color_hex(color: Gdk.RGBA) -> str:
    return "#{:02X}{:02X}{:02X}".format(
        *(round(channel * 255) for channel in (color.red, color.green, color.blue))
    )


def get_os_name() -> str:
    os_release = Path("/etc/os-release")
    if os_release.exists():
        try:
            values = {}
            for line in os_release.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    key, value = line.split("=", 1)
                    values[key] = value.strip().strip('"')
            return values.get("PRETTY_NAME", values.get("NAME", "Unknown"))
        except OSError:
            pass
    return platform.system() or "Unknown"




def make_page() -> Gtk.Box:
    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    page.set_border_width(24)
    return page


class SettingsWindow(Handy.ApplicationWindow):
    def __init__(self, application: Gtk.Application):
        super().__init__(application=application, title=tr("Settings"))
        self.set_default_size(920, 640)
        self.set_size_request(320, 240)

        self._interface_settings = interface_settings()
        self._window_button_settings = window_button_settings()
        self._stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.NONE,
        )
        self._stack.set_hexpand(True)
        self._stack.set_vexpand(True)
        self._add_wallpaper_page()
        self._add_appearance_page()
        self._stack.add_titled(DisplayPage(), "display", tr("Display"))
        for name, title, page_class in (
            ("wifi", tr("Wi-Fi"), WifiPage),
            ("cellular", tr("Cellular"), CellularPage),
            ("network", tr("Networking"), NetworkPage),
            ("bluetooth", "Bluetooth", BluetoothPage),
            ("audio", tr("Audio"), AudioPage),
            ("power", tr("Power & Battery"), PowerPage),
            ("datetime", tr("Date & Time"), DateTimePage),
            ("accessibility", tr("Text & Input"), AccessibilityPage),
        ):
            self._stack.add_titled(page_class(), name, title)
        self._add_advanced_page()
        self._add_lille_page()
        self._add_about_page()

        self._sidebar_list = self._make_sidebar()
        self._content_header = Handy.HeaderBar(title=tr("Wallpaper"))
        self._page_header_widgets = []
        self._content_header.set_show_close_button(True)
        self._back_button = Gtk.Button.new_from_icon_name(
            "go-previous-symbolic", Gtk.IconSize.BUTTON
        )
        self._back_button.set_tooltip_text("Back to Settings")
        self._back_button.get_style_context().add_class("image-button")
        self._back_button.connect("clicked", self._show_sidebar)
        self._back_button.set_no_show_all(True)
        self._back_button.hide()
        self._content_header.pack_start(self._back_button)

        sidebar_header = Handy.HeaderBar(title=tr("Settings"))
        sidebar_header.set_show_close_button(True)
        sidebar_pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sidebar_pane.set_size_request(220, -1)
        sidebar_pane.pack_start(sidebar_header, False, False, 0)
        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar_scroll.add(self._sidebar_list)
        sidebar_pane.pack_start(sidebar_scroll, True, True, 0)

        content_pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content_pane.set_size_request(280, -1)
        content_pane.pack_start(self._content_header, False, False, 0)
        content_pane.pack_start(self._stack, True, True, 0)

        separator = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        self._leaflet = Handy.Leaflet()
        self._leaflet.set_transition_type(Handy.LeafletTransitionType.SLIDE)
        self._leaflet.set_can_swipe_back(True)
        self._leaflet.add(sidebar_pane)
        self._leaflet.add(separator)
        self._leaflet.add(content_pane)
        self._leaflet.child_set_property(separator, "navigatable", False)
        self._leaflet.set_visible_child(sidebar_pane)
        self._sidebar_pane = sidebar_pane
        self._content_pane = content_pane

        header_group = Handy.HeaderGroup()
        header_group.add_header_bar(sidebar_header)
        header_group.add_header_bar(self._content_header)
        self._header_group = header_group
        self._leaflet.connect("notify::folded", self._on_folded_changed)
        self.add(self._leaflet)
        self._leaflet.show_all()
        self._on_sidebar_row_selected(self._sidebar_list, self._sidebar_list.get_selected_row())

    def open_section(self, name: str) -> bool:
        for row in self._sidebar_list.get_children():
            if row.page_name == name:
                self._sidebar_list.select_row(row)
                self._sidebar_list.emit("row-activated", row)
                return True
        return False

    def _make_sidebar(self) -> Gtk.ListBox:
        sidebar = Gtk.ListBox()
        sidebar.set_selection_mode(Gtk.SelectionMode.SINGLE)
        sidebar.set_activate_on_single_click(True)
        sidebar.get_style_context().add_class("navigation-sidebar")
        pages = (
            ("wifi", tr("Wi-Fi"), "network-wireless-symbolic"),
            ("cellular", tr("Cellular"), "network-cellular-symbolic"),
            ("network", tr("Networking"), "network-wired-symbolic"),
            ("bluetooth", "Bluetooth", "bluetooth-symbolic"),
            ("audio", tr("Audio"), "audio-volume-high-symbolic"),
            ("wallpaper", tr("Wallpaper"), "preferences-desktop-wallpaper-symbolic"),
            ("appearance", tr("Appearance"), "preferences-desktop-theme-symbolic"),
            ("display", tr("Display"), "preferences-desktop-display-symbolic"),
            ("power", tr("Power & Battery"), "battery-symbolic"),
            ("datetime", tr("Date & Time"), "preferences-system-time-symbolic"),
            ("accessibility", tr("Text & Input"), "preferences-desktop-accessibility-symbolic"),
            ("advanced", tr("Advanced"), "preferences-system-symbolic"),
            ("lille", "Lille", "security-high-symbolic"),
            ("about", tr("About"), "help-about-symbolic"),
        )
        first_row = None
        for page_name, title, icon_name in pages:
            if page_name == "lille" and self._stack.get_child_by_name(page_name) is None:
                continue
            row = Gtk.ListBoxRow()
            row.page_name = page_name
            row.page_title = title
            contents = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            contents.set_border_width(12)
            contents.pack_start(
                Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU),
                False, False, 0,
            )
            contents.pack_start(Gtk.Label(label=title, xalign=0), True, True, 0)
            row.add(contents)
            sidebar.add(row)
            if first_row is None:
                first_row = row
        sidebar.select_row(first_row)
        sidebar.connect("row-selected", self._on_sidebar_row_selected)
        sidebar.connect("row-activated", self._on_sidebar_row_activated)
        return sidebar

    def _add_wallpaper_page(self) -> None:
        page = PreferencesPage()
        widget = switch_row(group(page.body), tr("Wallpaper"), wallpaper_enabled())
        widget.connect("notify::active", self._on_wallpaper_toggled)
        config = load_config()
        self._saved_wallpaper = config["wallpaper"]
        self._wallpaper_choices = group(page.body, tr("Image"))
        self._wallpaper_choice = Gtk.ComboBoxText()
        for value, title in (("zohran", "Zohran"), ("shibuya", "Shibuya"), ("custom", tr("Custom image"))):
            self._wallpaper_choice.append(value, title)
        self._wallpaper_choice.set_active_id(
            self._saved_wallpaper if self._saved_wallpaper in ("zohran", "shibuya") else "custom"
        )
        self._custom_wallpaper = self._saved_wallpaper if self._saved_wallpaper not in ("zohran", "shibuya") else None
        action_row(self._wallpaper_choices, tr("Wallpaper image"), suffix=self._wallpaper_choice)
        self._custom_wallpaper_row = action_row(
            self._wallpaper_choices, tr("Choose custom image…"), self._custom_wallpaper or tr("Select an image file"),
            callback=self._choose_wallpaper,
        )
        self._wallpaper_choice.connect("changed", self._on_wallpaper_selected)
        lock_group = group(page.body, tr("Lock screen"))
        self._saved_lock_wallpaper = config.get("lock_wallpaper", "zohran")
        self._lock_wallpaper_choice = Gtk.ComboBoxText()
        for value, title in (("zohran", "Zohran"), ("shibuya", "Shibuya"), ("custom", tr("Custom image"))):
            self._lock_wallpaper_choice.append(value, title)
        self._restore_lock_wallpaper_choice()
        action_row(lock_group, tr("Lock screen image"), suffix=self._lock_wallpaper_choice)
        self._custom_lock_wallpaper_row = action_row(
            lock_group, tr("Choose custom lock screen image…"),
            self._saved_lock_wallpaper if self._saved_lock_wallpaper not in ("zohran", "shibuya")
            else tr("Select an image file"),
            callback=lambda: self._choose_wallpaper(lock_screen=True),
        )
        self._lock_wallpaper_choice.connect("changed", self._on_lock_wallpaper_selected)
        self._stack.add_titled(page, "wallpaper", tr("Wallpaper"))

    def _restore_lock_wallpaper_choice(self):
        self._lock_wallpaper_choice.set_active_id(
            self._saved_lock_wallpaper if self._saved_lock_wallpaper in ("zohran", "shibuya") else "custom")

    def _on_lock_wallpaper_selected(self, widget):
        value = widget.get_active_id()
        if value == "custom":
            self._choose_wallpaper(lock_screen=True)
        else:
            self._save_wallpaper_selection(value, lock_screen=True)
        widget.handler_block_by_func(self._on_lock_wallpaper_selected)
        self._restore_lock_wallpaper_choice()
        widget.handler_unblock_by_func(self._on_lock_wallpaper_selected)

    def _save_wallpaper_selection(self, value, *, lock_screen=False):
        try:
            if lock_screen:
                set_wallpaper(value, lock_screen=True)
            else:
                set_wallpaper(value)
        except (OSError, ValueError) as exc:
            dialog = Gtk.MessageDialog(
                transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.CLOSE, text="Could not save the wallpaper image.",
            )
            dialog.format_secondary_text(str(exc))
            dialog.run()
            dialog.destroy()
            return False
        if lock_screen:
            self._saved_lock_wallpaper = value
        else:
            self._saved_wallpaper = value
        return True

    def _restore_wallpaper_choice(self):
        self._wallpaper_choice.handler_block_by_func(self._on_wallpaper_selected)
        self._wallpaper_choice.set_active_id(
            self._saved_wallpaper if self._saved_wallpaper in ("zohran", "shibuya") else "custom"
        )
        self._wallpaper_choice.handler_unblock_by_func(self._on_wallpaper_selected)

    def _on_wallpaper_selected(self, widget):
        value = widget.get_active_id()
        if value == "custom":
            if self._custom_wallpaper:
                if not self._save_wallpaper_selection(self._custom_wallpaper):
                    self._restore_wallpaper_choice()
            else:
                self._choose_wallpaper()
        elif not self._save_wallpaper_selection(value):
            self._restore_wallpaper_choice()

    def _choose_wallpaper(self, *, lock_screen=False):
        dialog = Gtk.FileChooserDialog(
            title=tr("Choose lock screen wallpaper") if lock_screen else tr("Choose wallpaper"),
            transient_for=self, action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(tr("Cancel"), Gtk.ResponseType.CANCEL, tr("Select"), Gtk.ResponseType.OK)
        image_filter = Gtk.FileFilter()
        image_filter.set_name(tr("Images"))
        image_filter.add_pixbuf_formats()
        dialog.add_filter(image_filter)
        if dialog.run() == Gtk.ResponseType.OK:
            filename = dialog.get_filename()
            try:
                GdkPixbuf.Pixbuf.new_from_file(filename)
            except (GLib.Error, TypeError) as exc:
                error = Gtk.MessageDialog(
                    transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
                    buttons=Gtk.ButtonsType.CLOSE, text="Could not open the image.",
                )
                error.format_secondary_text(str(exc))
                error.run()
                error.destroy()
            else:
                if self._save_wallpaper_selection(filename, lock_screen=lock_screen):
                    if lock_screen:
                        self._custom_lock_wallpaper_row.set_subtitle(filename)
                    else:
                        self._custom_wallpaper = filename
                        self._custom_wallpaper_row.set_subtitle(filename)
        dialog.destroy()
        if lock_screen:
            self._lock_wallpaper_choice.handler_block_by_func(self._on_lock_wallpaper_selected)
            self._restore_lock_wallpaper_choice()
            self._lock_wallpaper_choice.handler_unblock_by_func(self._on_lock_wallpaper_selected)
        else:
            self._restore_wallpaper_choice()

    def _add_appearance_page(self) -> None:
        page = PreferencesPage()
        shell_group = group(page.body, tr("Yui mode"))
        self._saved_shell_mode = load_config()["shell"]
        self._shell_mode_row = choice_row(
            shell_group, tr("Mode"), [(mode, mode.upper() if mode == "tv" else mode.title())
                                  for mode in SHELL_OPTIONS],
            active=self._saved_shell_mode, changed=self._on_shell_mode_changed,
        )
        self._shell_mode_status = action_row(
            shell_group, tr("Log out and back in to apply mode changes."),
            tr("TV mode opens a fullscreen launcher with arrow-key navigation."),
        )
        style_group = group(page.body, tr("Style"))
        self._dark_mode_checkbox = switch_row(style_group, tr("Dark appearance"), False)
        if self._interface_settings is None:
            self._dark_mode_checkbox.set_sensitive(False)
            self._dark_mode_checkbox.set_tooltip_text(tr("Dark mode is not supported by this desktop"))
        else:
            self._dark_mode_checkbox.set_active(dark_mode_enabled(self._interface_settings))
            self._dark_mode_checkbox.connect("notify::active", self._on_dark_mode_toggled)
            for key in (COLOR_SCHEME_KEY, GTK_THEME_KEY):
                if setting_has_key(self._interface_settings, key):
                    self._interface_settings.connect(f"changed::{key}", self._on_dark_mode_setting_changed)
        self._palette_provider = Gtk.CssProvider()
        self._palette_preview: dict[str, str | None] = {}
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(), self._palette_provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
        )
        self.connect("destroy", lambda *_: Gtk.StyleContext.remove_provider_for_screen(
            self.get_screen(), self._palette_provider
        ))
        self._accent_button = Gtk.ColorButton(title=tr("Choose an accent color"), use_alpha=False)
        self._accent_button.set_rgba(self._current_palette_color("accent", {"accent": DEFAULT_ACCENT}))
        self._accent_button.connect("color-set", self._on_palette_color_set, "accent")
        for setting in ("gtk-theme-name", "gtk-application-prefer-dark-theme"):
            self.get_settings().connect_object(
                f"notify::{setting}", SettingsWindow._refresh_palette_preview, self
            )
        accent_row = action_row(
            style_group, tr("Accent color"), "", suffix=self._accent_button
        )
        accent_row.set_activatable_widget(self._accent_button)
        if get_choice("yui_rejuv_applaunch") == "enabled":
            self._add_launcher_appearance(page.body)
        self._stack.add_titled(page, "appearance", tr("Appearance"))

    def _add_launcher_appearance(self, page):
        config = load_config()
        launcher = group(page, tr("App launcher"))
        self._saved_launcher_layout = config["launcher_layout"]
        self._launcher_layout_row = choice_row(
            launcher, tr("App layout"), [("grid", tr("Grid")), ("list", tr("List"))],
            active=self._saved_launcher_layout, changed=self._on_launcher_layout_changed,
        )
        usage = switch_row(
            launcher, tr("Track frequently used apps"), config["launcher_track_usage"],
            subtitle=tr("Show the apps you open most often at the top of the launcher."),
        )
        usage.connect("notify::active", self._on_advanced_switch, "launcher_track_usage",
                      tr("Could not save the launcher setting."))

    def _on_launcher_layout_changed(self, layout):
        if layout == self._saved_launcher_layout:
            return
        try:
            config = load_config()
            config["launcher_layout"] = layout
            save_config(config)
        except (OSError, ValueError) as exc:
            self._launcher_layout_row.set_selected_index(
                LAUNCHER_LAYOUTS.index(self._saved_launcher_layout)
            )
            self._show_appearance_error(tr("Could not save the launcher setting."), exc)
        else:
            self._saved_launcher_layout = layout

    def _on_shell_mode_changed(self, shell: str) -> None:
        if shell == self._saved_shell_mode:
            return
        try:
            set_shell(shell)
        except (OSError, ValueError) as exc:
            self._shell_mode_row.set_selected_index(
                SHELL_OPTIONS.index(self._saved_shell_mode)
            )
            self._shell_mode_status.set_title("Could not save Yui mode.")
            self._shell_mode_status.set_subtitle(str(exc))
        else:
            self._saved_shell_mode = shell
            self._shell_mode_status.set_title(tr("Saved. Log out and back in to apply."))
            self._shell_mode_status.set_subtitle(
                tr("TV mode opens a fullscreen launcher with arrow-key navigation.")
            )

    def _add_advanced_page(self) -> None:
        page = make_page()
        appearance_group = group(page, tr("Appearance"))
        try:
            mode, _ = gtk4_appearance.load_profile()
            deletescape = (
                canonical_gtk_theme(self._desktop_gtk_theme()) in DELETESCAPE_THEMES
                or canonical_gtk_theme(self.get_settings().get_property("gtk-theme-name")) in DELETESCAPE_THEMES
                or gtk4_appearance.has_legacy_theme()
            )
        except OSError:
            mode, deletescape = None, False
        self._saved_gtk4_mode = mode or ("full" if deletescape else "off")
        self._gtk4_appearance_row = choice_row(
            appearance_group, tr("GTK 4 appearance"), GTK4_APPEARANCE_OPTIONS,
            active=self._saved_gtk4_mode, changed=self._on_gtk4_appearance_changed,
        )
        self._gtk4_appearance_row.set_tooltip_text(tr("Reopen GTK 4 apps to apply changes."))
        action_row(appearance_group, tr("Advanced color changer"), callback=self._open_palette_editor)
        reset_colors = Gtk.Button(label=tr("Reset"))
        reset_colors.connect("clicked", self._on_reset_palette)
        reset_colors_row = action_row(
            appearance_group, tr("Reset theme colors"), tr("Restore the DeletescapeUi palette."),
            suffix=reset_colors,
        )
        reset_colors_row.set_activatable_widget(reset_colors)
        config = load_config()
        nana = group(page, "Nana")
        self._add_nana_wordmark(nana, config)
        banners_only = switch_row(
            nana, tr("Hide apps without banners"), config.get("nana_banners_only", False),
        )
        banners_only.connect("notify::active", self._on_advanced_switch, "nana_banners_only",
                             tr("Could not save the Nana setting."))
        keyboard_group = group(page, tr("On-screen keyboard"))
        self._squeekboard_switch = switch_row(
            keyboard_group, "Squeekboard", config.get("squeekboard_enabled", False),
            subtitle=tr("Start Squeekboard with Yui. Log out and back in to apply. Requires Squeekboard to be installed."),
        )
        self._squeekboard_switch.connect(
            "notify::active", self._on_advanced_switch, "squeekboard_enabled",
            "Could not save the on-screen keyboard setting.",
        )
        title = Gtk.Label(label=tr("Phosh window-button fix"), xalign=0)
        page.pack_start(title, False, False, 0)
        description = Gtk.Label(
            label=(
                tr("Restore minimize, maximize, and close buttons in GTK apps "
                "after using Phosh. Undo hides these buttons, even if you "
                "have never applied the fix. "
                "This affects both desktops; switching Phosh modes may "
                "overwrite it again. You may need to reopen affected apps.")
            ),
            xalign=0,
        )
        description.set_line_wrap(True)
        description.set_max_width_chars(48)
        page.pack_start(description, False, False, 0)
        self._show_window_buttons = Gtk.Button(label=tr("Show window buttons"))
        self._undo_window_buttons = Gtk.Button(label=tr("Undo fix"))
        for button, enabled in (
            (self._show_window_buttons, True),
            (self._undo_window_buttons, False),
        ):
            button.connect("clicked", self._on_window_button_fix, enabled)
            page.pack_start(button, False, False, 0)
        self._window_button_status = Gtk.Label(xalign=0)
        self._window_button_status.set_line_wrap(True)
        self._window_button_status.set_max_width_chars(48)
        page.pack_start(self._window_button_status, False, False, 0)
        self._refresh_window_button_controls()
        if self._window_button_settings is not None:
            self._window_button_settings.connect(
                f"writable-changed::{BUTTON_LAYOUT_KEY}",
                lambda *_args: self._refresh_window_button_controls(),
            )
        self._add_mobile_layout_controls(page)
        self._add_software_rendering_controls(page)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(page)
        self._stack.add_titled(scroll, "advanced", tr("Advanced"))

    def _add_nana_wordmark(self, nana, config):
        mode = choice_row(nana, tr("Wordmark"), [
            ("nana", "Nana"),
            ("libitina", "LibitinaOS"),
            ("custom", tr("Custom text (standard)")),
            ("custom_medium", tr("Custom text (Inclusive Sans Medium)")),
        ], active=config["nana_wordmark"])
        entry = field(nana, tr("Custom text"), Gtk.Entry(text=config["nana_custom_text"]))
        save = Gtk.Button(label=tr("Save wordmark"))
        row = action_row(nana, tr("Restart Nana to apply."), suffix=save)
        row.set_activatable_widget(save)

        def update(*_args):
            row.set_title(tr("Restart Nana to apply."))
            custom = mode.get_active_id() in ("custom", "custom_medium")
            entry.set_sensitive(custom)
            save.set_sensitive(not custom or bool(entry.get_text().strip()))

        def apply(*_args):
            try:
                current = load_config()
                current["nana_wordmark"] = mode.get_active_id()
                current["nana_custom_text"] = entry.get_text().strip()
                save_config(current)
            except (OSError, ValueError) as exc:
                self._show_appearance_error(tr("Could not save the Nana setting."), exc)
            else:
                row.set_title(tr("Saved. Restart Nana to apply."))

        mode.connect("notify::selected-index", update)
        entry.connect("changed", update)
        save.connect("clicked", apply)
        update()

    def _on_advanced_switch(self, switch, _pspec, key, error_message) -> None:
        enabled = switch.get_active()
        try:
            config = load_config()
            config[key] = enabled
            save_config(config)
        except (OSError, ValueError) as exc:
            switch.handler_block_by_func(self._on_advanced_switch)
            switch.set_active(not enabled)
            switch.handler_unblock_by_func(self._on_advanced_switch)
            dialog = Gtk.MessageDialog(
                transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.CLOSE, text=error_message,
            )
            dialog.format_secondary_text(str(exc))
            dialog.run()
            dialog.destroy()

    def _add_mobile_layout_controls(self, page: Gtk.Box) -> None:
        page.pack_start(Gtk.Separator(), False, False, 0)
        description = Gtk.Label(
            label=(tr("Mobile layout options apply only to the mobile shell. "
                   "Desktop layout is unaffected. Values use logical pixels after display scaling. "
                   "Set the top safe inset to clear the bottom of a notch or camera hole.")),
            xalign=0, wrap=True,
        )
        description.set_max_width_chars(48)
        page.pack_start(Gtk.Label(label=tr("Mobile layout"), xalign=0), False, False, 0)
        page.pack_start(description, False, False, 0)
        layout = load_config().get("mobile_layout", MOBILE_LAYOUT_DEFAULTS)
        self._mobile_layout_inputs = {}
        for title, fields in (
            (tr("Status bar"), (
                ("status_bar_height", tr("Content height")),
                ("status_bar_padding_top", tr("Top padding")),
                ("status_bar_padding_bottom", tr("Bottom padding")),
                ("status_bar_padding_left", tr("Left padding")),
                ("status_bar_padding_right", tr("Right padding")),
            )),
            (tr("Navigation bar"), (
                ("navigation_bar_height", tr("Content height")),
                ("navigation_bar_osk_height", tr("Height with keyboard")),
            )),
            (tr("Safe screen insets"), (
                ("safe_inset_top", tr("Top")),
                ("safe_inset_bottom", tr("Bottom")),
                ("safe_inset_left", tr("Left")),
                ("safe_inset_right", tr("Right")),
            )),
        ):
            section = group(page, title)
            for key, label in fields:
                minimum = 16 if key.endswith("height") else 0
                spin = Gtk.SpinButton.new_with_range(minimum, 512, 1)
                spin.set_numeric(True)
                spin.set_digits(0)
                spin.set_width_chars(3)
                spin.set_value(layout.get(key, MOBILE_LAYOUT_DEFAULTS[key]))
                action_row(section, label, suffix=spin)
                self._mobile_layout_inputs[key] = spin
        save = Gtk.Button(label=tr("Save mobile layout"))
        save.connect("clicked", self._save_mobile_layout)
        page.pack_start(save, False, False, 0)
        self._mobile_layout_status = Gtk.Label(xalign=0, wrap=True)
        self._mobile_layout_status.set_max_width_chars(48)
        page.pack_start(self._mobile_layout_status, False, False, 0)

    def _save_mobile_layout(self, *_args) -> None:
        config = load_config()
        layout = dict(config.get("mobile_layout", {}))
        for key, spin in self._mobile_layout_inputs.items():
            spin.update()
            layout[key] = spin.get_value_as_int()
        config["mobile_layout"] = layout
        try:
            save_config(config)
        except (OSError, ValueError) as exc:
            self._mobile_layout_status.set_text(f"Could not save mobile layout: {exc}")
        else:
            self._mobile_layout_status.set_text(
                tr("Saved. Log out and back in to apply to the mobile shell. Desktop layout is unaffected.")
            )

    def _add_lille_page(self):
        if get_choice("enable_lille_config") != "enabled":
            return
        config = load_config()
        page = make_page()
        description = Gtk.Label(
            label=(tr("Lille theft protection can watch the charger, nearby Wi-Fi networks, or both. "
                   "With networks configured, it arms after seeing any trusted SSID or BSSID. "
                   "Without networks, it arms only when Yui starts plugged in. "
                   "Saved changes apply next session.")), xalign=0, wrap=True)
        description.set_max_width_chars(48)
        page.pack_start(description, False, False, 0)
        self._lille_enabled = Gtk.CheckButton(label=tr("Enable Lille"))
        self._lille_enabled.set_active(config.get("enable_lille", False))
        page.pack_start(self._lille_enabled, False, False, 0)
        page.pack_start(Gtk.Label(label=tr("Return location"), xalign=0), False, False, 0)
        self._lille_location = Gtk.Entry(text=config.get("lille_location", "the front desk"))
        page.pack_start(self._lille_location, False, False, 0)
        self._lille_networks = {}
        for key, title in (("lille_ssids", tr("Trusted SSIDs — one network name per line")),
                           ("lille_bssids", tr("Trusted BSSIDs — one access-point address per line"))):
            caption = Gtk.Label(label=title, xalign=0, wrap=True)
            caption.set_max_width_chars(48)
            page.pack_start(caption, False, False, 0)
            editor = Gtk.TextView()
            editor.set_wrap_mode(Gtk.WrapMode.NONE)
            editor.get_buffer().set_text('\n'.join(config.get(key, [])))
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scroll.set_shadow_type(Gtk.ShadowType.IN)
            scroll.set_size_request(-1, 100)
            scroll.add(editor)
            page.pack_start(scroll, False, False, 0)
            self._lille_networks[key] = editor
        self._lille_require_charger = Gtk.CheckButton(label=tr("Also require the charger to be disconnected"))
        self._lille_require_charger.set_active(config.get("lille_require_charger", True))
        page.pack_start(self._lille_require_charger, False, False, 0)
        hint = Gtk.Label(label=tr("This option applies only when trusted networks are configured."),
                         xalign=0, wrap=True)
        hint.set_max_width_chars(48)
        page.pack_start(hint, False, False, 0)
        page.pack_start(Gtk.Label(label=tr("Delay before tripping (seconds)"), xalign=0), False, False, 0)
        self._lille_delay = Gtk.SpinButton.new_with_range(0, 86400, 1)
        self._lille_delay.set_value(config.get("lille_delay_seconds", 0))
        page.pack_start(self._lille_delay, False, False, 0)
        self._lille_disable_screen = Gtk.CheckButton(label=tr("Disable the screen when Lille trips"))
        self._lille_disable_screen.set_active(config.get("lille_disable_screen", True))
        page.pack_start(self._lille_disable_screen, False, False, 0)
        self._lille_persist = Gtk.CheckButton(label=tr("Keep the trip after reboot"))
        self._lille_persist.set_active(config.get("lille_persist_trip", False))
        page.pack_start(self._lille_persist, False, False, 0)
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        save = Gtk.Button(label=tr("Save Lille settings"))
        save.connect("clicked", self._save_lille)
        reset = Gtk.Button(label=tr("Clear saved trip"))
        reset.connect("clicked", self._clear_lille_trip)
        actions.pack_start(save, False, False, 0)
        actions.pack_start(reset, False, False, 0)
        page.pack_start(actions, False, False, 0)
        self._lille_status = Gtk.Label(
            label=tr("Saved trip: yes") if config.get("lille_trip_value", False) else tr("Saved trip: no"),
            xalign=0, wrap=True)
        self._lille_status.set_max_width_chars(48)
        page.pack_start(self._lille_status, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(page)
        self._stack.add_titled(scroll, "lille", "Lille")

    def _save_lille(self, *_args):
        config = load_config()
        config.update(enable_lille=self._lille_enabled.get_active(),
                      lille_location=self._lille_location.get_text(),
                      lille_require_charger=self._lille_require_charger.get_active(),
                      lille_delay_seconds=self._lille_delay.get_value_as_int(),
                      lille_disable_screen=self._lille_disable_screen.get_active(),
                      lille_persist_trip=self._lille_persist.get_active())
        for key, editor in self._lille_networks.items():
            buffer = editor.get_buffer()
            lines = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).splitlines()
            config[key] = [line.strip() if key == "lille_bssids" else line for line in lines if line]
        try:
            save_config(config)
        except (OSError, ValueError) as exc:
            self._lille_status.set_text(str(exc))
        else:
            self._lille_status.set_text(tr("Saved. Log out and back in to apply."))

    def _clear_lille_trip(self, *_args):
        config = load_config()
        config['lille_trip_value'] = False
        try:
            save_config(config)
        except (OSError, ValueError) as exc:
            self._lille_status.set_text(str(exc))
        else:
            self._lille_status.set_text(tr("Saved trip cleared. Restart the Yui session to reset an active trip."))

    def _add_software_rendering_controls(self, page: Gtk.Box) -> None:
        page.pack_start(Gtk.Separator(), False, False, 0)
        page.pack_start(Gtk.Label(label=tr("Software rendering"), xalign=0), False, False, 0)
        description = Gtk.Label(
            label=(
                tr("Launch these apps with software rendering when opened from Yui. "
                "Use the Desktop ID shown by right-clicking an app and choosing "
                "Details, including .desktop. Changes apply the next time you "
                "launch the app; close any running instance first.")
            ),
            xalign=0, wrap=True,
        )
        description.set_max_width_chars(48)
        page.pack_start(description, False, False, 0)
        entry_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._software_app_entry = Gtk.Entry()
        self._software_app_entry.set_placeholder_text("org.example.App.desktop")
        self._software_app_entry.set_hexpand(True)
        self._software_app_entry.connect("activate", self._add_software_app)
        entry_row.pack_start(self._software_app_entry, True, True, 0)
        add = Gtk.Button(label=tr("Add"))
        add.connect("clicked", self._add_software_app)
        entry_row.pack_end(add, False, False, 0)
        page.pack_start(entry_row, False, False, 0)
        self._software_app_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        page.pack_start(self._software_app_list, False, False, 0)
        self._software_app_status = Gtk.Label(xalign=0, wrap=True)
        self._software_app_status.set_max_width_chars(48)
        page.pack_start(self._software_app_status, False, False, 0)
        self._refresh_software_apps()

    def _refresh_software_apps(self) -> None:
        for row in self._software_app_list.get_children():
            row.destroy()
        app_ids = load_config()["software_rendering_apps"]
        for app_id in app_ids:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, margin=8)
            label = Gtk.Label(label=app_id, xalign=0, selectable=True, wrap=True)
            label.set_max_width_chars(32)
            row.pack_start(label, True, True, 0)
            remove = Gtk.Button.new_from_icon_name("list-remove-symbolic", Gtk.IconSize.BUTTON)
            remove.set_tooltip_text(f"Remove {app_id}")
            remove.connect("clicked", self._remove_software_app, app_id)
            row.pack_end(remove, False, False, 0)
            self._software_app_list.add(row)
        if not app_ids:
            self._software_app_list.add(Gtk.Label(label=tr("No applications added."), xalign=0, margin=8))
        self._software_app_list.show_all()

    def _save_software_apps(self, app_ids: list[str]) -> bool:
        try:
            set_software_rendering_apps(app_ids)
        except (OSError, ValueError) as exc:
            self._software_app_status.set_text(f"Could not save: {exc}")
            return False
        self._software_app_status.set_text(tr("Saved. Applies to the next launch from Yui."))
        self._refresh_software_apps()
        return True

    def _add_software_app(self, _widget) -> None:
        app_id = self._software_app_entry.get_text().strip()
        if not app_id:
            self._software_app_status.set_text(tr("Enter a desktop ID first."))
            return
        app_ids = load_config()["software_rendering_apps"]
        if app_id in app_ids:
            self._software_app_status.set_text(tr("This application is already in the list."))
            return
        if self._save_software_apps([*app_ids, app_id]):
            self._software_app_entry.set_text("")

    def _remove_software_app(self, _button: Gtk.Button, app_id: str) -> None:
        app_ids = load_config()["software_rendering_apps"]
        self._save_software_apps([item for item in app_ids if item != app_id])

    def _refresh_window_button_controls(self) -> None:
        supported = self._window_button_settings is not None
        writable = supported and self._window_button_settings.is_writable(
            BUTTON_LAYOUT_KEY
        )
        self._show_window_buttons.set_sensitive(writable)
        self._undo_window_buttons.set_sensitive(writable)
        if not supported:
            self._window_button_status.set_text(
                tr("Window-button settings are not supported by this desktop.")
            )
        elif not writable:
            self._window_button_status.set_text(
                tr("The window-button layout is locked by your administrator.")
            )

    def _on_window_button_fix(self, _button: Gtk.Button, enabled: bool) -> None:
        if self._window_button_settings is None:
            return
        try:
            set_window_button_fix(self._window_button_settings, enabled)
        except (OSError, GLib.Error) as exc:
            self._window_button_status.set_text(str(exc))
        else:
            self._window_button_status.set_text(
                tr("Window buttons enabled.") if enabled else tr("Window buttons hidden.")
            )
        self._refresh_window_button_controls()

    def _add_about_page(self) -> None:
        page = PreferencesPage()
        identity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12)
        icon = Gtk.Image.new_from_icon_name("computer-symbolic", Gtk.IconSize.DIALOG)
        icon.set_pixel_size(64)
        identity.pack_start(icon, False, False, 0)
        name = Gtk.Label(label=get_os_name(), wrap=True, justify=Gtk.Justification.CENTER)
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_scale_new(1.4))
        attrs.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
        name.set_attributes(attrs)
        identity.pack_start(name, False, False, 0)
        page.body.pack_start(identity, False, False, 0)
        details = group(page.body, tr("System"))
        for title, text in ((tr("Device name"), platform.node()), (tr("Kernel"), platform.release()),
                            (tr("Architecture"), platform.machine())):
            action_row(details, title, text)
        machine = group(page.body, tr("Machine"))
        for title, text in machine_details():
            action_row(machine, tr(title), tr("Unknown") if text == "Unknown" else text)
        add_legal_section(page)
        self._stack.add_titled(page, "about", tr("About"))

    def _on_sidebar_row_selected(
        self, _sidebar: Gtk.ListBox, row: Gtk.ListBoxRow | None
    ) -> None:
        if row is None:
            return
        self._stack.set_visible_child_name(row.page_name)
        self._content_header.set_title(row.page_title)
        for widget in self._page_header_widgets:
            self._content_header.remove(widget)
        page = self._stack.get_visible_child()
        self._page_header_widgets = list(getattr(page, "header_actions", []))
        refresh = getattr(page, "refresh_button", None)
        if refresh:
            self._page_header_widgets.append(refresh)
        for widget in self._page_header_widgets:
            self._content_header.pack_end(widget)
            widget.show_all()

    def _on_sidebar_row_activated(
        self, _sidebar: Gtk.ListBox, _row: Gtk.ListBoxRow
    ) -> None:
        self._leaflet.set_visible_child(self._content_pane)

    def _show_sidebar(self, _button: Gtk.Button) -> None:
        self._leaflet.set_visible_child(self._sidebar_pane)

    def _on_folded_changed(self, leaflet: Handy.Leaflet, _pspec) -> None:
        folded = leaflet.get_folded()
        self._back_button.set_visible(folded)
        self._header_group.set_decorate_all(folded)

    def _desktop_gtk_theme(self) -> str:
        settings = self._interface_settings
        if settings is not None and setting_has_key(settings, GTK_THEME_KEY):
            return settings.get_string(GTK_THEME_KEY)
        return ""

    def _on_gtk4_appearance_changed(self, mode: str) -> None:
        if mode not in gtk4_appearance.MODES or mode == self._saved_gtk4_mode:
            return
        settings = self._interface_settings
        gtk_settings = self.get_settings()
        desktop_theme = self._desktop_gtk_theme()
        theme = canonical_gtk_theme(desktop_theme)
        desktop_uses_deletescape = theme in DELETESCAPE_THEMES
        dark = self._dark_mode_checkbox.get_active()
        desktop_changed = False
        try:
            next_theme = (
                gtk4_appearance.gtk3_theme_name(theme, mode) if desktop_uses_deletescape else theme
            )
            change_desktop = desktop_uses_deletescape and next_theme != desktop_theme
            if change_desktop and not settings.is_writable(GTK_THEME_KEY):
                raise OSError("Your administrator has locked the desktop theme setting.")
            previous_mode, palette = gtk4_appearance.load_profile()
            if previous_mode is None:
                user_css = gtk3_user_stylesheet()
                if user_css.is_file():
                    palette = gtk4_appearance.managed_palette(user_css.read_bytes()) | palette
            if change_desktop:
                desktop_changed = settings.set_string(GTK_THEME_KEY, next_theme)
                if not desktop_changed:
                    raise OSError("Could not update the desktop theme setting.")
            save_gtk4_theme(mode, dark, palette)
        except (OSError, GLib.Error) as exc:
            if desktop_changed and self._desktop_gtk_theme() == next_theme:
                settings.set_string(GTK_THEME_KEY, desktop_theme)
            self._gtk4_appearance_row.set_selected_index(gtk4_appearance.MODES.index(self._saved_gtk4_mode))
            self._show_appearance_error("Could not change GTK 4 appearance.", exc)
            return
        self._saved_gtk4_mode = mode
        if desktop_changed:
            gtk_settings.set_property("gtk-theme-name", next_theme)

    def _on_dark_mode_toggled(self, checkbox, _pspec=None) -> None:
        settings = self._interface_settings
        if settings is None:
            return

        enabled = checkbox.get_active()
        changes = {}
        if setting_has_key(settings, COLOR_SCHEME_KEY):
            scheme = "prefer-dark" if enabled else "default"
            if settings.get_string(COLOR_SCHEME_KEY) != scheme:
                changes[COLOR_SCHEME_KEY] = scheme

        theme = self._desktop_gtk_theme()
        canonical = canonical_gtk_theme(theme)
        next_theme = next(
            (dark if enabled else light for light, dark in THEME_VARIANTS
             if canonical.casefold() in (light.casefold(), dark.casefold())),
            theme,
        )
        deletescape = next_theme in DELETESCAPE_THEMES
        try:
            mode, palette = gtk4_appearance.load_profile()
            if mode is not None and deletescape:
                next_theme = gtk4_appearance.gtk3_theme_name(next_theme, mode)
            if next_theme != theme:
                changes[GTK_THEME_KEY] = next_theme
            if any(not settings.is_writable(key) for key in changes):
                raise OSError("Your administrator has locked the appearance settings.")
            if deletescape:
                save_gtk_theme("gtk-3.0", canonical_gtk_theme(next_theme), enabled)
            if mode is not None:
                save_gtk4_theme(mode, enabled, palette)
            elif deletescape:
                save_gtk_theme("gtk-4.0", next_theme, enabled)
            for key, value in changes.items():
                if not settings.set_string(key, value):
                    raise OSError("Could not update the desktop appearance settings.")
        except (OSError, GLib.Error) as exc:
            self._on_dark_mode_setting_changed(settings, "")
            self._show_appearance_error("Could not change dark appearance.", exc)
        else:
            if deletescape:
                gtk_settings = self.get_settings()
                if gtk_settings.get_property("gtk-theme-name") != next_theme:
                    gtk_settings.set_property("gtk-theme-name", next_theme)
                gtk_settings.set_property("gtk-application-prefer-dark-theme", enabled)

    def _theme_palette(self) -> dict[str, str]:
        settings = self.get_settings()
        theme = settings.get_property("gtk-theme-name")
        dark = settings.get_property("gtk-application-prefer-dark-theme")
        if canonical_gtk_theme(theme) not in DELETESCAPE_THEMES:
            theme = DELETESCAPE_DARK_THEME if dark else DELETESCAPE_THEME
        provider = Gtk.CssProvider.get_named(theme, "dark" if dark else None)
        colors = dict(THEME_COLOR_RULE.findall(provider.to_string()))
        return {name: colors[name] for name in PALETTE_COLORS if name in colors} | {
            "accent": colors.get("accent", DEFAULT_ACCENT),
        }

    def _current_palette_color(self, name: str, defaults: dict[str, str]) -> Gdk.RGBA:
        found, color = self.get_style_context().lookup_color(name)
        if not found:
            color = Gdk.RGBA()
            color.parse(defaults.get(name, "#000000"))
        return color

    def _open_palette_editor(self) -> None:
        dialog = Gtk.Dialog(title=tr("Advanced color changer"), transient_for=self, modal=True)
        dialog.set_default_size(400, 500)
        dialog.add_button(tr("Close"), Gtk.ResponseType.CLOSE)
        dialog.connect("response", lambda dialog, _response: dialog.destroy())
        page = PreferencesPage()
        dialog.get_content_area().pack_start(page, True, True, 0)
        actions = Gtk.Box(spacing=8, homogeneous=True)
        page.body.pack_start(actions, False, False, 0)
        import_button = Gtk.Button(label=tr("Import JSON…"))
        export_button = Gtk.Button(label=tr("Export JSON…"))
        actions.pack_start(import_button, True, True, 0)
        actions.pack_start(export_button, True, True, 0)
        colors = group(page.body)
        defaults = self._theme_palette()
        pickers = {}
        for name, label in PALETTE_COLORS.items():
            button = Gtk.ColorButton(title=tr("Choose {label} color").format(label=label.lower()), use_alpha=False)
            button.set_rgba(self._current_palette_color(name, defaults))
            button.connect("color-set", self._on_palette_color_set, name)
            row = action_row(colors, label, name, suffix=button)
            row.set_activatable_widget(button)
            pickers[name] = button
        import_button.connect("clicked", self._import_palette, dialog, pickers)
        export_button.connect("clicked", self._export_palette, dialog)
        dialog.show_all()

    def _choose_palette_file(self, parent: Gtk.Window, *, save: bool) -> Path | None:
        chooser = Gtk.FileChooserNative.new(
            tr("Export color scheme") if save else tr("Import color scheme"),
            parent, Gtk.FileChooserAction.SAVE if save else Gtk.FileChooserAction.OPEN,
            tr("Export") if save else tr("Import"), tr("Cancel"),
        )
        file_filter = Gtk.FileFilter()
        file_filter.set_name(tr("JSON files"))
        file_filter.add_mime_type("application/json")
        file_filter.add_pattern("*.json")
        chooser.add_filter(file_filter)
        if save:
            chooser.set_current_name("deletescapeui-colors.json")
            chooser.set_do_overwrite_confirmation(True)
        try:
            if chooser.run() == Gtk.ResponseType.ACCEPT:
                filename = chooser.get_filename()
                if filename:
                    return Path(filename)
            return None
        finally:
            chooser.destroy()

    def _import_palette(
        self, _button: Gtk.Button, parent: Gtk.Window, pickers: dict[str, Gtk.ColorButton]
    ) -> None:
        path = self._choose_palette_file(parent, save=False)
        if path is None:
            return
        try:
            colors = read_palette_file(path)
            self._apply_palette(colors)
        except (OSError, ValueError, GLib.Error) as exc:
            self._show_appearance_error("Could not import the color scheme.", exc, parent)
            return

        for name in colors:
            pickers[name].set_rgba(self._current_palette_color(name, {}))

    def _export_palette(self, _button: Gtk.Button, parent: Gtk.Window) -> None:
        path = self._choose_palette_file(parent, save=True)
        if path is None:
            return
        defaults = self._theme_palette()
        colors = {
            name: color_hex(self._current_palette_color(name, defaults)) for name in PALETTE_COLORS
        }
        content = (json.dumps(colors, indent=2) + "\n").encode("utf-8")
        try:
            Gio.File.new_for_path(str(path)).replace_contents(
                content, None, False, Gio.FileCreateFlags.NONE, None
            )
        except GLib.Error as exc:
            self._show_appearance_error("Could not export the color scheme.", exc, parent)

    def _on_palette_color_set(self, button: Gtk.ColorButton, name: str) -> None:
        try:
            self._apply_palette({name: color_hex(button.get_rgba())})
        except (OSError, GLib.Error) as exc:
            button.set_rgba(self._current_palette_color(name, self._theme_palette()))
            self._show_appearance_error("Could not save the theme color.", exc, button.get_toplevel())
            return

    def _apply_palette(self, colors: dict[str, str]) -> None:
        update_palette_overrides(colors, dark=self._dark_mode_checkbox.get_active())
        self._palette_preview.update(colors)
        self._refresh_palette_preview()

    def _on_reset_palette(self, _button: Gtk.Button) -> None:
        try:
            changed = update_palette_overrides(dark=self._dark_mode_checkbox.get_active())
        except (OSError, GLib.Error) as exc:
            self._show_appearance_error("Could not reset the theme colors.", exc)
            return
        if changed:
            # GTK keeps its startup stylesheet loaded until the process exits.
            self._palette_preview.update(dict.fromkeys(changed))
            self._refresh_palette_preview()

    def _refresh_palette_preview(self, *_args) -> None:
        if not self._palette_preview:
            return
        defaults = self._theme_palette() if None in self._palette_preview.values() else {}
        rules = []
        for name, value in self._palette_preview.items():
            color = value if value is not None else defaults.get(name)
            if color is not None:
                rules.append(f"@define-color {name} {color};")
        self._palette_provider.load_from_data("\n".join(rules).encode("ascii"))
        self._accent_button.set_rgba(self._current_palette_color("accent", {"accent": DEFAULT_ACCENT}))

    def _show_appearance_error(
        self, message: str, error: Exception, parent: Gtk.Window | None = None
    ) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=parent or self, modal=True, message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE, text=message,
        )
        dialog.format_secondary_text(str(error))
        dialog.run()
        dialog.destroy()

    def _on_dark_mode_setting_changed(
        self, settings: Gio.Settings, _key: str
    ) -> None:
        active = dark_mode_enabled(settings)
        if self._dark_mode_checkbox.get_active() != active:
            self._dark_mode_checkbox.handler_block_by_func(
                self._on_dark_mode_toggled
            )
            self._dark_mode_checkbox.set_active(active)
            self._dark_mode_checkbox.handler_unblock_by_func(
                self._on_dark_mode_toggled
            )

    def _on_wallpaper_toggled(self, checkbox, _pspec=None) -> None:
        enabled = checkbox.get_active()
        try:
            set_wallpaper_enabled(enabled)
        except OSError as exc:
            checkbox.handler_block_by_func(self._on_wallpaper_toggled)
            checkbox.set_active(not enabled)
            checkbox.handler_unblock_by_func(self._on_wallpaper_toggled)
            dialog = Gtk.MessageDialog(
                transient_for=self, modal=True,
                message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.CLOSE,
                text="Could not save the wallpaper setting.",
            )
            dialog.format_secondary_text(str(exc))
            dialog.run()
            dialog.destroy()


class SettingsApplication(Gtk.Application):
    def __init__(self):
        super().__init__(
            application_id="org.libitina.Yui.Settings",
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self.add_main_option(
            "section", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
            "Open a settings section (for example, wifi or bluetooth)", "SECTION",
        )

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        Handy.init()

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        section = command_line.get_options_dict().lookup_value("section")
        if len(command_line.get_arguments()) > 1:
            error = "Unexpected positional arguments. Use --section SECTION to open a page."
        elif section is None:
            self.activate()
            return 0
        elif self._show_settings(section.get_string()):
            return 0
        else:
            error = f"Unknown or unavailable settings section: {section.get_string()!r}"

        if hasattr(command_line, "printerr_literal"):
            command_line.printerr_literal(error + "\n")
        else:
            print(error, file=sys.stderr)
        return 2

    def do_activate(self) -> None:
        self._show_settings()

    def _show_settings(self, section: str | None = None) -> bool:
        window = self.get_active_window()
        new_window = window is None
        if new_window:
            window = SettingsWindow(self)
        if section is not None and not window.open_section(section):
            if new_window:
                window.destroy()
            return False
        window.show_all()
        window.present()
        return True


def main() -> int:
    GLib.set_prgname("org.libitina.Yui.Settings")
    return SettingsApplication().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
