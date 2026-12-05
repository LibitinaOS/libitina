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

"""Dismissible GTK warnings for shell components that fail to start."""

from gi.repository import GLib


def show_startup_warning(title: str, details: str) -> bool:
    """Show a warning from the GTK main loop and remove the idle source."""
    from gi.repository import Gtk

    dialog = Gtk.MessageDialog(
        title=title,
        message_type=Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.NONE,
        text=title,
    )
    dialog.format_secondary_text(details)
    dialog.add_button("Okay!", Gtk.ResponseType.OK)
    dialog.connect("response", lambda widget, _response: widget.destroy())
    dialog.show_all()
    return GLib.SOURCE_REMOVE
