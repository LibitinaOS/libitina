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

"""Share the running locker's lifetime with shell surfaces over the session bus."""

import os

from gi.repository import Gio

LOCK_NAME = os.environ.get("YUI_DBUS_NAME", "org.libitina.Yui") + ".LockScreen"


class LockPresence:
    """Publish lock state; D-Bus also releases it if the locker process exits."""

    def __init__(self):
        self._owner = Gio.bus_own_name(
            Gio.BusType.SESSION, LOCK_NAME, Gio.BusNameOwnerFlags.NONE,
            None, None, None)

    def close(self):
        if self._owner is not None:
            Gio.bus_unown_name(self._owner)
            self._owner = None


class LockStateMonitor:
    """Resolve existing lock state as well as subsequent lock/unlock changes."""

    def __init__(self, changed):
        self._changed = changed
        self._watch = Gio.bus_watch_name(
            Gio.BusType.SESSION, LOCK_NAME, Gio.BusNameWatcherFlags.NONE,
            self._appeared, self._vanished)

    def _appeared(self, *_args):
        self._changed(True)

    def _vanished(self, *_args):
        self._changed(False)

    def close(self):
        if self._watch is not None:
            Gio.bus_unwatch_name(self._watch)
            self._watch = None
