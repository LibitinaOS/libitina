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

"""Power actions shared by the desktop launcher and both control centers."""

from pathlib import Path
import sys

from gi.repository import GLib, Gtk

from yui_i18n import translator
from backend import run_session_action
from shell_widgets import show_error_dialog

tr = translator("yuihirasawa")


def create_power_menu(parent, on_success, on_error=None):
    """Build session actions with the same confirmations and error handling."""
    def activate(_item, label, command, confirm):
        if confirm:
            dialog = Gtk.MessageDialog(
                transient_for=parent,
                modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.CANCEL,
                text=tr("{action}?").format(action=label),
            )
            dialog.format_secondary_text(tr("Any unsaved work may be lost."))
            dialog.add_button(label, Gtk.ResponseType.OK)
            response = dialog.run()
            dialog.destroy()
            if response != Gtk.ResponseType.OK:
                return
        try:
            run_session_action(command)
            on_success()
        except GLib.Error as exc:
            if on_error is not None:
                on_error(tr("Could not {action}").format(action=label.lower()), exc.message)
            else:
                show_error_dialog(parent, tr("Could not {action}").format(action=label.lower()), exc.message)

    menu = Gtk.Menu()
    for label, command, confirm in (
        # arranged as:
        # display label | command | should show warning

        # (tr("Lock"), ("loginctl", "lock-session"), False), # todo: add logind integration to our locker
        # for now we simply call the locker itself
        (tr("Lock"), (sys.executable, str(Path(__file__).with_name("locker.py").resolve())), False),
        # todo: add a log out option

        # power options
        (tr("Suspend"), ("systemctl", "suspend"), True),
        (tr("Restart"), ("systemctl", "reboot"), True),
        (tr("Power Off"), ("systemctl", "poweroff"), True),
    ):
        item = Gtk.MenuItem(label=label)
        item.connect("activate", activate, label, command, confirm)
        menu.append(item)
    menu.append(Gtk.SeparatorMenuItem())
    kill_shell = Gtk.MenuItem(label=tr("Kill Shell"))
    kill_shell.connect("activate", lambda _item: Gtk.main_quit())
    menu.append(kill_shell)
    menu.show_all()
    return menu
