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

"""Run the OpenWidgets pane for the lifetime of a single taskbar activation."""

import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell

from shell_widgets import animate_window_from_edge, close_animated_panel, round_window_corners
from velocity import get_choice
from yui_i18n import translator

tr = translator("yuihirasawa")
SERVER_URL = "http://127.0.0.1:8765/"
WIDGETS_WIDTH = 335
FEED_WIDTH = 965
PANE_MARGIN = 8
PANE_RADIUS = 12
OPAQUE_FRAME_PADDING = 6


def main():
    window = Gtk.Window(title=tr("OpenWidgets"))
    window.set_decorated(False)
    round_window_corners(window)
    window.set_size_request(WIDGETS_WIDTH, -1)
    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_namespace(window, "yui-openwidgets")
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.TOP)
    for edge in (GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM):
        GtkLayerShell.set_anchor(window, edge, True)
        GtkLayerShell.set_margin(window, edge, PANE_MARGIN)
    GtkLayerShell.set_exclusive_zone(window, 0)
    GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.ON_DEMAND)

    pages = Gtk.Stack()
    status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    status_box.set_margin_start(12)
    status_box.set_margin_end(12)
    status_box.set_valign(Gtk.Align.CENTER)
    status = Gtk.Label(wrap=True)
    status_box.pack_start(status, False, False, 0)
    pages.add_named(status_box, "status")

    use_opaque_frame = False
    try:
        gi.require_version("WebKit2", "4.1")
        from gi.repository import WebKit2
    except (ImportError, ValueError) as exc:
        print(f"Yui: WebKitGTK unavailable: {exc}", file=sys.stderr)
        status.set_text(tr("OpenWidgets requires WebKitGTK 4.1 to display the pane."))
    else:
        choice = get_choice("yui_fix_openwidgets_wv_2026-12")
        version = (WebKit2.get_major_version(), WebKit2.get_minor_version())
        use_opaque_frame = choice == "enabled_always" or (choice == "enabled" and version == (2, 54))

        manager = WebKit2.UserContentManager()
        if not use_opaque_frame:
            manager.add_style_sheet(WebKit2.UserStyleSheet.new(
                f"html {{ clip-path: inset(0 round {PANE_RADIUS}px); }}",
                WebKit2.UserContentInjectedFrames.TOP_FRAME,
                WebKit2.UserStyleLevel.USER, None, None,
            ))
        manager.register_script_message_handler("yuiFeedExpanded")

        def resize_pane(_manager, message):
            display = window.get_display()
            monitor = display.get_monitor_at_window(window.get_window()) if window.get_window() else None
            width = FEED_WIDTH if message.get_js_value().to_boolean() else WIDGETS_WIDTH
            if monitor is not None:
                width = min(width, monitor.get_geometry().width - 2 * PANE_MARGIN)
            window.set_size_request(width, -1)
            window.resize(1, 1)

        manager.connect("script-message-received::yuiFeedExpanded", resize_pane)
        manager.add_script(WebKit2.UserScript.new(
            """
            (() => {
                if (location.origin !== 'http://127.0.0.1:8765') return;
                let lastExpanded;
                const reportFeedSize = () => {
                    const expanded = document.body.classList.contains('feed-expanded');
                    if (expanded === lastExpanded) return;
                    lastExpanded = expanded;
                    window.webkit.messageHandlers.yuiFeedExpanded.postMessage(expanded);
                };
                new MutationObserver(reportFeedSize).observe(document.body, {
                    attributes: true, attributeFilter: ['class']
                });
                reportFeedSize();
            })();
            """,
            WebKit2.UserContentInjectedFrames.TOP_FRAME,
            WebKit2.UserScriptInjectionTime.END,
            ["http://127.0.0.1/*"], None,
        ))
        view = WebKit2.WebView.new_with_user_content_manager(manager)
        if use_opaque_frame:
            found, background = window.get_style_context().lookup_color("theme_bg_color")
            if not found:
                background = Gdk.RGBA()
                background.parse("#131313")
            background.alpha = 1
        else:
            background = Gdk.RGBA(0, 0, 0, 0)
        view.set_background_color(background)
        pages.add_named(view, "web")
        retry = Gtk.Button(label=tr("Retry"))
        retry.set_halign(Gtk.Align.CENTER)
        status_box.pack_start(retry, False, False, 0)

        def load_page(*_args):
            pages.set_visible_child_name("web")
            view.load_uri(SERVER_URL)

        def show_load_error(_view, _event, _uri, error):
            print(f"Yui: could not load OpenWidgets: {error.message}", file=sys.stderr)
            status.set_text(tr("Could not connect to the OpenWidgets server."))
            pages.set_visible_child_name("status")
            return True

        view.connect("load-failed", show_load_error)
        retry.connect("clicked", load_page)
        view.show()
        load_page()

    def close_pane(*_args):
        close_animated_panel(window, destroy=True)
        return GLib.SOURCE_REMOVE

    def on_key_press(_window, event):
        if event.keyval == Gdk.KEY_Escape:
            close_pane()
            return True
        return False

    window.add(pages)
    animate_window_from_edge(
        window, GtkLayerShell.Edge.LEFT, radius=PANE_RADIUS,
        padding=OPAQUE_FRAME_PADDING if use_opaque_frame else 0,
    )
    window.connect("key-press-event", on_key_press)
    window.connect("destroy", lambda *_: Gtk.main_quit())
    # The taskbar owns the write end. A second click, lock, or taskbar exit closes it.
    GLib.io_add_watch(sys.stdin, GLib.PRIORITY_DEFAULT, GLib.IO_HUP | GLib.IO_ERR, close_pane)
    window.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
