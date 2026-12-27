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

from panel_animation import sliding_stack
from yui_i18n import translator

tr = translator("yuihirasawa")
SERVER_URL = "http://127.0.0.1:8765/"
WIDGETS_WIDTH = 335
FEED_WIDTH = 965


def main():
    window = Gtk.Window(title=tr("OpenWidgets"))
    window.set_decorated(False)
    window.set_size_request(WIDGETS_WIDTH, -1)
    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_namespace(window, "yui-openwidgets")
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.TOP)
    for edge in (GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM):
        GtkLayerShell.set_anchor(window, edge, True)
    GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.ON_DEMAND)

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
    title = Gtk.Label(label=tr("OpenWidgets"))
    title.set_margin_start(8)
    toolbar.pack_start(title, False, False, 0)
    close_button = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.BUTTON)
    close_button.set_tooltip_text(tr("Close OpenWidgets"))
    close_button.get_accessible().set_name(tr("Close OpenWidgets"))
    toolbar.pack_end(close_button, False, False, 0)
    content.pack_start(toolbar, False, False, 0)
    pages = Gtk.Stack()
    content.pack_start(pages, True, True, 0)
    status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    status_box.set_margin_start(12)
    status_box.set_margin_end(12)
    status_box.set_valign(Gtk.Align.CENTER)
    status = Gtk.Label(wrap=True)
    status_box.pack_start(status, False, False, 0)
    pages.add_named(status_box, "status")

    try:
        gi.require_version("WebKit2", "4.1")
        from gi.repository import WebKit2
    except (ImportError, ValueError) as exc:
        print(f"Yui: WebKitGTK unavailable: {exc}", file=sys.stderr)
        status.set_text(tr("OpenWidgets requires WebKitGTK 4.1 to display the pane."))
    else:
        manager = WebKit2.UserContentManager()
        manager.register_script_message_handler("yuiFeedExpanded")

        def resize_pane(_manager, message):
            display = window.get_display()
            monitor = display.get_monitor_at_window(window.get_window()) if window.get_window() else None
            width = FEED_WIDTH if message.get_js_value().to_boolean() else WIDGETS_WIDTH
            if monitor is not None:
                width = min(width, monitor.get_geometry().width)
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
        window._close_shell_panel(True)
        return GLib.SOURCE_REMOVE

    def on_key_press(_window, event):
        if event.keyval == Gdk.KEY_Escape:
            close_pane()
            return True
        return False

    window.add(content)
    sliding_stack(window, Gtk.StackTransitionType.SLIDE_RIGHT, Gtk.StackTransitionType.SLIDE_LEFT)
    close_button.connect("clicked", close_pane)
    window.connect("key-press-event", on_key_press)
    window.connect("destroy", lambda *_: Gtk.main_quit())
    # The taskbar owns the write end. A second click, lock, or taskbar exit closes it.
    GLib.io_add_watch(sys.stdin, GLib.PRIORITY_DEFAULT, GLib.IO_HUP | GLib.IO_ERR, close_pane)
    window.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
