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

"""Nana's idle monitor and bouncing TV screensaver."""

import mimetypes
import sys
import threading
from urllib.parse import unquote, urlsplit

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, Gio, GLib, Gtk, GtkLayerShell, Pango, PangoCairo

from status_backend import MPRIS_PATH, MPRIS_PLAYER, MPRIS_PREFIX, _session_call

IDLE_MS = 5_000  # Temporary debug timeout. Normally 120_000 ms.
SAVER_BUS = "org.freedesktop.ScreenSaver"


# Some distributions ship PyWayland with only the core Wayland bindings.
# Version 1 tracks session idle time and respects compositor inhibitors.
IDLE_PROTOCOL_XML = """
<protocol name="ext_idle_notify_v1">
  <interface name="ext_idle_notifier_v1" version="1">
    <request name="destroy" type="destructor"/>
    <request name="get_idle_notification">
      <arg name="id" type="new_id" interface="ext_idle_notification_v1"/>
      <arg name="timeout" type="uint"/>
      <arg name="seat" type="object" interface="wl_seat"/>
    </request>
  </interface>
  <interface name="ext_idle_notification_v1" version="1">
    <request name="destroy" type="destructor"/>
    <event name="idled"/>
    <event name="resumed"/>
  </interface>
</protocol>
"""


def _idle_notifier():
    try:
        from pywayland.protocol.ext_idle_notify_v1 import ExtIdleNotifierV1
    except ImportError:
        from backend import WaylandWindowCollector
        ExtIdleNotifierV1 = WaylandWindowCollector._generate_protocol_class(
            IDLE_PROTOCOL_XML, "ext_idle_notify_v1", "ExtIdleNotifierV1",
            ("ext_idle_notifier_v1", "ext_idle_notification_v1"),
        )
        if ExtIdleNotifierV1 is None:
            raise RuntimeError("PyWayland cannot load or generate ext_idle_notify_v1")
    return ExtIdleNotifierV1


def playing_video(props):
    if props.get("PlaybackStatus") != "Playing":
        return False
    metadata = props.get("Metadata", {})
    for key in ("xesam:contentType", "xesam:mimeType", "mpris:contentType", "xesam:mediaType"):
        kind = str(metadata.get(key, "")).lower().split("/")[0]
        if kind in ("audio", "video"):
            return kind == "video"
    try:
        path = unquote(urlsplit(metadata.get("xesam:url", "")).path)
        mime = mimetypes.guess_type(path)[0]
    except (ValueError, TypeError):
        return False
    return bool(mime and mime.startswith("video/")) or path.lower().endswith((".mkv", ".m4v", ".webm"))


def inhibited():
    """Run potentially slow bus queries outside the GTK thread."""
    try:
        names = _session_call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                              "org.freedesktop.DBus", "ListNames")[0]
    except RuntimeError:
        return True
    for name in names:
        if not name.startswith(MPRIS_PREFIX):
            continue
        try:
            props = _session_call(name, MPRIS_PATH, "org.freedesktop.DBus.Properties",
                                  "GetAll", MPRIS_PLAYER)[0]
        except RuntimeError:
            continue
        if playing_video(props):
            return True
    try:
        system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        locks = system.call_sync("org.freedesktop.login1", "/org/freedesktop/login1",
                                 "org.freedesktop.login1.Manager", "ListInhibitors",
                                 None, None, Gio.DBusCallFlags.NO_AUTO_START, 750, None).unpack()[0]
        if any("idle" in lock[0].split(":") for lock in locks):
            return True
    except GLib.Error:
        pass  # Systems without logind still have Wayland idle inhibition.
    if "org.gnome.SessionManager" in names:
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            return bus.call_sync("org.gnome.SessionManager", "/org/gnome/SessionManager",
                                 "org.gnome.SessionManager", "IsInhibited", GLib.Variant("(u)", (8,)),
                                 None, Gio.DBusCallFlags.NO_AUTO_START, 750, None).unpack()[0]
        except GLib.Error:
            pass
    return False


def bounce(distance, limit):
    if limit <= 0:
        return 0
    return limit - abs(distance % (2 * limit) - limit)


class SaverWindow(Gtk.Window):
    def __init__(self, dismiss):
        super().__init__(decorated=False)
        if GtkLayerShell.is_supported():
            GtkLayerShell.init_for_window(self)
            GtkLayerShell.set_namespace(self, "yui-tv-screensaver")
            GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.EXCLUSIVE)
            GtkLayerShell.set_exclusive_zone(self, -1)
            for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                         GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
                GtkLayerShell.set_anchor(self, edge, True)
        else:
            self.fullscreen()
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.TOUCH_MASK |
                        Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
        for event in ("key-press-event", "button-press-event", "touch-event", "scroll-event",
                      "delete-event"):
            self.connect(event, dismiss)
        self.connect("realize", self._hide_cursor)
        self.layout = self.create_pango_layout("Ranboo")
        self.font_size = 0
        self.started = GLib.get_monotonic_time()
        self.connect("draw", self._draw)
        self.add_tick_callback(self._tick)

    def _hide_cursor(self, *_):
        self.get_window().set_cursor(Gdk.Cursor.new_for_display(self.get_display(), Gdk.CursorType.BLANK_CURSOR))

    def _tick(self, *_):
        self.queue_draw()
        return True

    def _draw(self, _, cr):
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        width, height = self.get_allocated_width(), self.get_allocated_height()
        size = max(1, min(width // 10, height // 9))
        if size != self.font_size:
            font = Pango.FontDescription.from_string("Inclusive Sans Bold")
            font.set_absolute_size(size * Pango.SCALE)
            self.layout.set_font_description(font)
            self.font_size = size
        ink, _ = self.layout.get_pixel_extents()
        elapsed = (GLib.get_monotonic_time() - self.started) / 1_000_000
        x = bounce(width * (0.13 + elapsed * 0.09), width - ink.width)
        y = bounce(height * (0.29 + elapsed * 0.127), height - ink.height)
        cr.move_to(x - ink.x, y - ink.y)
        cr.set_source_rgb(1, 1, 1)
        PangoCairo.show_layout(cr, self.layout)
        return True


class ScreenSaver:
    def __init__(self):
        self.window = None
        self.display = None
        self.watch = self.timer = self.owner = 0
        self.idle = self.busy = False
        self.locked = True
        self.cookies = {}
        self.serial = 0
        self.registrations = []
        try:
            self._connect_idle()
        except Exception as exc:
            print(f"Nana screensaver unavailable: {exc}", file=sys.stderr)
            self.close()
            return
        self.owner = Gio.bus_own_name(Gio.BusType.SESSION, SAVER_BUS,
                                      Gio.BusNameOwnerFlags.DO_NOT_QUEUE, None, self._register, None)

    def _connect_idle(self):
        from pywayland.client import Display
        from pywayland.protocol.wayland import WlSeat

        ExtIdleNotifierV1 = _idle_notifier()

        self.display = Display()
        self.display.connect()
        registry = self.display.get_registry()
        globals_by_name = {}
        registry.dispatcher["global"] = lambda _, name, interface, version: globals_by_name.update({interface: name})
        self.display.roundtrip()
        self.seat = registry.bind(globals_by_name["wl_seat"], WlSeat, 1)
        self.notifier = registry.bind(globals_by_name["ext_idle_notifier_v1"], ExtIdleNotifierV1, 1)
        self.notification = self.notifier.get_idle_notification(IDLE_MS, self.seat)
        self.notification.dispatcher["idled"] = self._idled
        self.notification.dispatcher["resumed"] = self._resumed
        self.display.flush()
        self.watch = GLib.io_add_watch(self.display.get_fd(), GLib.PRIORITY_DEFAULT,
                                       GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._dispatch)

    def _dispatch(self, _, flags):
        if flags & (GLib.IO_HUP | GLib.IO_ERR):
            self.watch = 0
            self.close()
            return False
        self.display.dispatch(block=True)
        self.display.flush()
        return True

    def _register(self, bus, _name):
        # Support both common object paths and release cookies on client exit.
        interface = Gio.DBusNodeInfo.new_for_xml("""
          <node><interface name="org.freedesktop.ScreenSaver">
            <method name="Inhibit"><arg type="s" direction="in"/><arg type="s" direction="in"/>
              <arg type="u" direction="out"/></method>
            <method name="UnInhibit"><arg type="u" direction="in"/></method>
          </interface></node>""").interfaces[0]
        self.bus = bus
        for path in ("/org/freedesktop/ScreenSaver", "/ScreenSaver"):
            self.registrations.append(bus.register_object(path, interface, self._method, None, None))
        self.subscription = bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus",
            "NameOwnerChanged", "/org/freedesktop/DBus", None, Gio.DBusSignalFlags.NONE, self._changed)

    def _changed(self, bus, sender, path, interface, signal, params):
        name, _, new = params.unpack()
        if not new:
            self.cookies = {k: v for k, v in self.cookies.items() if v != name}

    def _method(self, bus, sender, path, interface, method, params, invocation):
        if method == "Inhibit":
            self.serial += 1
            self.cookies[self.serial] = sender
            self._hide()
            invocation.return_value(GLib.Variant("(u)", (self.serial,)))
        else:
            cookie, = params.unpack()
            if self.cookies.get(cookie) == sender:
                del self.cookies[cookie]
            invocation.return_value(None)

    def set_locked(self, locked):
        self.locked = locked
        if locked:
            self._hide()

    def _resumed(self, *_):
        self.dismiss()

    def _idled(self, *_):
        self.idle = True
        if not self.timer:
            self.timer = GLib.timeout_add_seconds(2, self._check)
        self._check()

    def _check(self):
        if not (self.busy or self.locked or self.cookies):
            self.busy = True
            threading.Thread(target=self._query, daemon=True).start()
        return True

    def _query(self):
        blocked = True
        try:
            blocked = inhibited()
        finally:
            GLib.idle_add(self._update, blocked)

    def _update(self, blocked):
        self.busy = False
        if blocked or not self.idle or self.locked or self.cookies:
            self._hide()
        elif self.window is None:
            self.window = SaverWindow(self.dismiss)
            self.window.show_all()

    def _hide(self):
        if self.window is not None:
            self.window.destroy()
            self.window = None

    def dismiss(self, *_):
        self.idle = False
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self._hide()
        return True

    def close(self):
        self.dismiss()
        if self.watch:
            GLib.source_remove(self.watch)
            self.watch = 0
        if self.display:
            self.display.disconnect()
            self.display = None
        if self.registrations:
            self.bus.signal_unsubscribe(self.subscription)
            for registration in self.registrations:
                self.bus.unregister_object(registration)
            self.registrations.clear()
        if self.owner:
            Gio.bus_unown_name(self.owner)
            self.owner = 0
