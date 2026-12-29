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

"""Session-bus command for opening the running shell's existing launcher."""

import os

from gi.repository import Gio, GLib

NAME = os.environ.get("YUI_DBUS_NAME", "org.libitina.Yui")
PATH = "/org/libitina/Yui"
INTERFACE = "org.libitina.Yui.Launcher"


class LauncherControl:
    def __init__(self, launcher, control_center=None):
        self._launcher = launcher
        self._control_center = control_center
        self._connection = None
        self._interface = Gio.DBusNodeInfo.new_for_xml(
            f'<node><interface name="{INTERFACE}"><method name="Open"/>'
            '<method name="ToggleControlCenter"/></interface></node>'
        ).interfaces[0]
        self._owner = Gio.bus_own_name(Gio.BusType.SESSION, NAME,
                                       Gio.BusNameOwnerFlags.NONE, self._acquired, None, None)

    def _acquired(self, connection, _name):
        self._connection = connection
        self._registration = connection.register_object(
            PATH, self._interface, self._call, None, None)

    def _call(self, _connection, _sender, _path, _interface, _method, _parameters, invocation):
        if _method == "ToggleControlCenter":
            if self._control_center is None:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.NotSupported",
                                             "This shell has no Control Center shortcut.")
            else:
                self._control_center()
                invocation.return_value(None)
            return
        opener = getattr(self._launcher, "open", None)
        if opener is not None:
            opener()
        else:
            self._launcher.show_all()
            self._launcher.present()
        invocation.return_value(None)

    def close(self):
        if self._connection:
            self._connection.unregister_object(self._registration)
        Gio.bus_unown_name(self._owner)


def _call_shell(method, target):
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        connection.call_sync(NAME, PATH, INTERFACE, method, None, None,
                             Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
    except GLib.Error as exc:
        import sys
        print(f"Could not open Yui {target}: {exc.message}", file=sys.stderr)
        return 1
    return 0


def open_launcher():
    return _call_shell("Open", "launcher")


def toggle_control_center():
    return _call_shell("ToggleControlCenter", "Control Center")
