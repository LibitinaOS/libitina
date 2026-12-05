#!/usr/bin/env python3
# Peppy - an application for the Yui shell.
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


from collections import defaultdict
from dataclasses import dataclass
import logging
from shutil import which
import subprocess
from threading import Thread
from time import monotonic

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Handy", "1")

from gi.repository import Gtk, Handy, Gio, GLib

PK_SERVICE = "org.freedesktop.PackageKit"
PK_PATH = "/org/freedesktop/PackageKit"
PK_INTERFACE = "org.freedesktop.PackageKit"
PK_TRANSACTION = "org.freedesktop.PackageKit.Transaction"

# PackageKit filter bitfields
FILTER_NONE = 1 << 1
FILTER_INSTALLED = 1 << 2
FILTER_NOT_INSTALLED = 1 << 3
FILTER_NEWEST = 1 << 16
FILTER_ARCH = 1 << 18
FILTER_APPLICATION = 1 << 22

# PackageKit information enums
INFO_INSTALLED = 1
INFO_AVAILABLE = 2

# PackageKit transaction flags
FLAG_NONE = 1 << 0
METADATA_TIMEOUT = 30


class PackageKit:
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

        self.proxy = Gio.DBusProxy.new_sync(
            self.bus,
            Gio.DBusProxyFlags.NONE,
            None,
            PK_SERVICE,
            PK_PATH,
            PK_INTERFACE,
            None
        )

        self.transactions = {}

    def transaction(
        self,
        method,
        parameters=None,
        on_package=None,
        on_progress=None,
        on_finished=None,
        on_error=None
    ):
        tx = None
        handlers = []
        errors = []
        completed = False
        timeout = None
        cancellable = Gio.Cancellable()

        def report_error(message):
            errors.append(message)
            if on_error:
                on_error(message)

        def finish(success):
            nonlocal completed
            if completed:
                return

            completed = True
            if timeout is not None:
                GLib.source_remove(timeout)
            if tx is not None:
                for handler in handlers:
                    tx.disconnect(handler)
                self.transactions.pop(tx.get_object_path(), None)
            if on_finished:
                on_finished(success and not errors)

        def timed_out():
            nonlocal timeout
            timeout = None
            cancellable.cancel()
            if tx is not None:
                tx.call("Cancel", None, Gio.DBusCallFlags.NONE, -1, None, None)
            report_error(f"{method} timed out.")
            finish(False)
            return GLib.SOURCE_REMOVE

        def signal_received(proxy, sender, signal, params):
            values = params.unpack()
            if signal == "Package" and on_package:
                on_package(*values)
            elif signal == "ErrorCode":
                report_error(values[1])
            elif signal == "Finished":
                finish(values[0] == 1)

        def properties_changed(proxy, changed, invalidated):
            properties = changed.unpack()
            if on_progress and "Percentage" in properties:
                on_progress(properties["Percentage"])

        def method_called(proxy, result):
            if completed:
                return
            try:
                proxy.call_finish(result)
            except GLib.Error as error:
                report_error(error.message)
                finish(False)

        def proxy_ready(source, result):
            nonlocal tx
            if completed:
                return
            try:
                tx = Gio.DBusProxy.new_finish(result)
            except GLib.Error as error:
                report_error(error.message)
                finish(False)
                return

            self.transactions[tx.get_object_path()] = tx
            handlers.extend((
                tx.connect("g-signal", signal_received),
                tx.connect("g-properties-changed", properties_changed)
            ))
            tx.call(
                method,
                parameters,
                Gio.DBusCallFlags.NONE,
                -1,
                cancellable,
                method_called
            )

        def created(proxy, result):
            if completed:
                return
            try:
                path = proxy.call_finish(result).unpack()[0]
            except GLib.Error as error:
                report_error(error.message)
                finish(False)
                return

            Gio.DBusProxy.new(
                self.bus, Gio.DBusProxyFlags.NONE, None,
                PK_SERVICE, path, PK_TRANSACTION, cancellable, proxy_ready
            )

        # Metadata requests must finish even if PackageKit never emits Finished.
        if method in ("GetPackages", "GetUpdates", "SearchDetails", "RefreshCache"):
            timeout = GLib.timeout_add_seconds(METADATA_TIMEOUT, timed_out)
        self.proxy.call(
            "CreateTransaction",
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            cancellable,
            created
        )


@dataclass(frozen=True)
class FlatpakRef:
    scope: str
    remote: str
    ref: str
    name: str
    description: str
    version: str

    @property
    def key(self):
        return self.scope, self.remote, self.ref


class Flatpak:
    def __init__(self, executable):
        self.executable = executable
        self.catalog = {}

    def command(self, *args, deadline=None):
        timeout = None
        if deadline is not None:
            timeout = deadline - monotonic()
            if timeout <= 0:
                raise RuntimeError(f"flatpak {args[0]} timed out.")

        try:
            result = subprocess.run(
                [self.executable, *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"flatpak {args[0]} timed out.") from error

        if result.returncode:
            raise RuntimeError(
                result.stderr.strip() or result.stdout.strip()
                or f"flatpak {args[0]} exited with status {result.returncode}."
            )

        return result.stdout

    def rows(self, command, columns, *args, deadline):
        output = self.command(
            command, f"--columns={','.join(columns)}", *args, deadline=deadline
        )
        for line in output.splitlines():
            fields = line.split("\t")
            yield (fields + [""] * len(columns))[:len(columns)]

    @staticmethod
    def scope_option(scope):
        if scope in ("user", "system"):
            return f"--{scope}"
        return f"--installation={scope}"

    def installed(self, apps_only, deadline):
        columns = ("ref", "installation", "origin", "name", "description", "version")
        options = ("--app",) if apps_only else ()
        return [
            FlatpakRef(scope, remote, f"app/{ref}" if apps_only and ref.count("/") == 2 else ref,
                       name, description, version)
            for ref, scope, remote, name, description, version
            in self.rows("list", columns, *options, deadline=deadline)
            if ref and scope
        ]

    def remotes(self, deadline):
        # With all installations selected, the first option is the installation ID.
        return [
            (options.split(",")[0] or "system", name)
            for name, options in self.rows("remotes", ("name", "options"), deadline=deadline)
            if name and "no-enumerate" not in options.split(",")
        ]

    def remote_refs(self, scope, remote, deadline, updates=False):
        key = scope, remote
        if not updates:
            cached = self.catalog.get(key)
            if cached and cached[0] is not None and monotonic() - cached[0] < 300:
                return cached[1]

        options = ("--updates", "--arch=*", "--all") if updates else ("--app",)
        columns = ("ref", "name", "description", "version")
        refs = [
            FlatpakRef(scope, remote, ref, name, description, version)
            for ref, name, description, version in self.rows(
                "remote-ls", columns, self.scope_option(scope), *options, "--", remote,
                deadline=deadline
            )
        ]
        if not updates:
            self.catalog[key] = monotonic(), refs
        return refs

    def load(self, page, query):
        deadline = monotonic() + METADATA_TIMEOUT
        installed = self.installed(apps_only=page != "updates", deadline=deadline)
        errors = []
        if page == "installed":
            refs = installed
        else:
            if page == "updates":
                remotes = dict.fromkeys(
                    (ref.scope, ref.remote) for ref in installed if ref.remote
                )
            else:
                remotes = self.remotes(deadline)

            installed_refs = {(ref.scope, ref.ref) for ref in installed}
            refs = []
            for scope, remote in remotes:
                try:
                    remote_refs = self.remote_refs(
                        scope, remote, deadline, updates=page == "updates"
                    )
                except (OSError, RuntimeError) as error:
                    errors.append(f"{remote} ({scope})\n{error}")
                    remote_refs = (
                        self.catalog.get((scope, remote), (0, ()))[1]
                        if page == "explore" else ()
                    )
                refs.extend(
                    ref for ref in remote_refs
                    if page == "updates" or (ref.scope, ref.ref) not in installed_refs
                )

        query = query.casefold()
        refs = [
            ref for ref in refs
            if ref.ref.count("/") == 3
            and query in f"{ref.ref} {ref.name} {ref.description}".casefold()
        ]
        return refs, errors

    def transact(self, action, scope, *args):
        self.command(
            action, self.scope_option(scope), "--noninteractive", "--assumeyes", "--", *args
        )

    def refresh(self):
        deadline = monotonic() + METADATA_TIMEOUT
        errors = []
        for scope, remote in self.remotes(deadline):
            try:
                self.command("update", self.scope_option(scope), "--appstream",
                             "--noninteractive", "--", remote, deadline=deadline)
            except (OSError, RuntimeError) as error:
                errors.append(f"{remote} ({scope})\n{error}")
            else:
                if (scope, remote) in self.catalog:
                    _, refs = self.catalog[scope, remote]
                    self.catalog[scope, remote] = None, refs
        if errors:
            raise RuntimeError("\n\n".join(errors))


class PackageRow(Gtk.ListBoxRow):
    def __init__(self, info, package_id, summary, window, flatpak=None):
        super().__init__()

        self.info = info
        self.package_id = package_id
        self.flatpak = flatpak

        if flatpak:
            _, app_id, arch, branch = flatpak.ref.split("/")
            self.name = flatpak.name or app_id
            details = [flatpak.version, branch, arch, "Flatpak", flatpak.remote, flatpak.scope]
        else:
            name, version, arch, *_ = package_id.split(";") + ["", ""]
            self.name = name
            details = [version, arch]

        self.installed = info == INFO_INSTALLED

        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12
        )

        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        icon = Gtk.Image.new_from_icon_name(
            "application-x-executable",
            Gtk.IconSize.DIALOG
        )

        icon.set_pixel_size(48)

        box.pack_start(icon, False, False, 0)

        text_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4
        )

        title = Gtk.Label(xalign=0)

        title.set_markup(
            "<b>" + GLib.markup_escape_text(self.name) + "</b>"
        )

        summary_label = Gtk.Label(
            label=summary or "No description available",
            xalign=0
        )

        summary_label.set_line_wrap(True)
        summary_label.set_max_width_chars(45)

        version_label = Gtk.Label(
            label=" · ".join(filter(None, details)),
            xalign=0
        )

        version_label.get_style_context().add_class("dim-label")

        text_box.pack_start(title, False, False, 0)
        text_box.pack_start(summary_label, False, False, 0)
        text_box.pack_start(version_label, False, False, 0)

        box.pack_start(text_box, True, True, 0)

        if window.current_page == "updates":
            action = "Update"
            style = "suggested-action"

        elif self.installed:
            action = "Remove"
            style = "destructive-action"

        else:
            action = "Install"
            style = "suggested-action"

        button = Gtk.Button(label=action)
        button.set_valign(Gtk.Align.CENTER)
        button.get_style_context().add_class(style)

        button.connect(
            "clicked",
            lambda _: window.package_action(self)
        )

        box.pack_end(button, False, False, 0)

        self.add(box)


class StoreWindow(Handy.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application)

        self.set_title("Package Store")
        self.set_default_size(850, 650)

        executable = which("flatpak")
        self.flatpak = Flatpak(executable) if executable else None
        try:
            self.pk = PackageKit()
            if self.flatpak and not self.pk.proxy.get_name_owner():
                self.pk = None
        except GLib.Error:
            if not self.flatpak:
                raise
            self.pk = None

        self.busy = False
        self.progress_timer = None
        self.progress_indeterminate = False
        self.current_page = "explore"
        self.update_ids = []
        self.flatpak_updates = []
        self.seen_packages = set()
        self.search_timeout = None

        self.build_interface()
        self.show_all()

        self.progress.hide()
        self.update_all_button.hide()

        self.load_page("explore")

    def build_interface(self):
        self.root = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL
        )

        self.add(self.root)

        # Header bar

        header = Handy.HeaderBar()
        header.set_show_close_button(True)

        self.root.pack_start(header, False, False, 0)

        refresh_button = Gtk.Button.new_from_icon_name(
            "view-refresh-symbolic",
            Gtk.IconSize.BUTTON
        )

        refresh_button.set_tooltip_text("Refresh repositories")
        refresh_button.connect("clicked", self.refresh_cache)

        header.pack_start(refresh_button)

        self.refresh_button = refresh_button

        # Main navigation

        self.stack = Gtk.Stack()

        self.stack.set_transition_type(
            Gtk.StackTransitionType.CROSSFADE
        )

        self.switcher = Handy.ViewSwitcher()
        self.switcher.set_stack(self.stack)

        self.switcher.set_policy(
            Handy.ViewSwitcherPolicy.WIDE
        )

        title = Handy.ViewSwitcherTitle()
        title.set_stack(self.stack)
        title.set_title("Package Store")

        header.set_custom_title(title)

        # Search bar

        search_clamp = Handy.Clamp()
        search_clamp.set_maximum_size(750)

        self.search_entry = Gtk.SearchEntry()

        self.search_entry.set_placeholder_text(
            "Search applications..."
        )

        self.search_entry.set_margin_top(12)
        self.search_entry.set_margin_bottom(12)
        self.search_entry.set_margin_start(12)
        self.search_entry.set_margin_end(12)

        self.search_entry.connect(
            "search-changed",
            self.search_changed
        )

        self.search_entry.connect(
            "activate",
            self.search_activated
        )

        search_clamp.add(self.search_entry)

        self.root.pack_start(search_clamp, False, False, 0)

        # Transaction progress

        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(True)
        self.progress.set_no_show_all(True)

        self.root.pack_start(self.progress, False, False, 0)

        # Application pages

        self.pages = {}

        for name, title_text, icon_name in [
            ("explore", "Explore", "system-search-symbolic"),
            ("installed", "Installed", "emblem-ok-symbolic"),
            ("updates", "Updates", "software-update-available-symbolic")
        ]:
            page = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL
            )

            scrolled = Gtk.ScrolledWindow()

            scrolled.set_policy(
                Gtk.PolicyType.NEVER,
                Gtk.PolicyType.AUTOMATIC
            )

            clamp = Handy.Clamp()
            clamp.set_maximum_size(800)
            clamp.set_tightening_threshold(600)

            package_list = Gtk.ListBox()

            package_list.set_selection_mode(
                Gtk.SelectionMode.NONE
            )

            package_list.get_style_context().add_class(
                "content"
            )

            package_list.set_margin_start(12)
            package_list.set_margin_end(12)
            package_list.set_margin_top(12)
            package_list.set_margin_bottom(12)

            package_list.set_header_func(
                self.row_header
            )

            placeholder = Gtk.Label(
                label="No packages found."
            )

            placeholder.set_margin_top(48)
            placeholder.set_margin_bottom(48)
            placeholder.show()

            package_list.set_placeholder(placeholder)

            clamp.add(package_list)
            scrolled.add(clamp)

            page.pack_start(scrolled, True, True, 0)

            self.stack.add_titled(page, name, title_text)

            self.stack.child_set_property(
                page,
                "icon-name",
                icon_name
            )

            self.pages[name] = package_list

        self.root.pack_start(self.stack, True, True, 0)

        # Update all button

        self.update_all_button = Gtk.Button(
            label="Install All Updates"
        )

        self.update_all_button.set_no_show_all(True)

        self.update_all_button.get_style_context().add_class(
            "suggested-action"
        )

        self.update_all_button.set_margin_start(12)
        self.update_all_button.set_margin_end(12)
        self.update_all_button.set_margin_bottom(12)

        self.update_all_button.connect(
            "clicked",
            self.update_all
        )

        self.root.pack_start(
            self.update_all_button,
            False,
            False,
            0
        )

        # Status bar

        self.status = Gtk.Label(label="Ready", xalign=0)

        self.status.set_margin_start(12)
        self.status.set_margin_end(12)
        self.status.set_margin_top(6)
        self.status.set_margin_bottom(6)

        self.status.get_style_context().add_class("dim-label")

        self.root.pack_start(self.status, False, False, 0)

        # Adaptive bottom navigation

        bottom_switcher = Handy.ViewSwitcherBar()
        bottom_switcher.set_stack(self.stack)

        title.bind_property(
            "title-visible",
            bottom_switcher,
            "reveal",
            0
        )

        self.root.pack_end(
            bottom_switcher,
            False,
            False,
            0
        )

        self.stack.connect(
            "notify::visible-child-name",
            self.page_changed
        )

    @staticmethod
    def row_header(row, before):
        if before is not None:
            row.set_header(
                Gtk.Separator(
                    orientation=Gtk.Orientation.HORIZONTAL
                )
            )
        else:
            row.set_header(None)

    def page_changed(self, stack, _):
        if not self.busy:
            self.cancel_search_timeout()
            self.load_page(stack.get_visible_child_name())

    def cancel_search_timeout(self):
        if self.search_timeout is not None:
            GLib.source_remove(self.search_timeout)
            self.search_timeout = None

    def search_changed(self, entry):
        self.cancel_search_timeout()

        if self.busy:
            return

        self.search_timeout = GLib.timeout_add(
            450,
            self.perform_search
        )

    def search_activated(self, entry):
        self.cancel_search_timeout()
        self.perform_search()

    def perform_search(self):
        self.search_timeout = None

        if not self.busy:
            self.load_page(self.current_page)

        return GLib.SOURCE_REMOVE

    def set_busy(self, busy, message=""):
        self.busy = busy

        self.search_entry.set_sensitive(not busy)
        self.stack.set_sensitive(not busy)
        self.refresh_button.set_sensitive(not busy)
        self.update_all_button.set_sensitive(not busy)

        if busy:
            self.progress.set_fraction(0)
            self.progress.set_text(message)
            self.progress.show()
            self.progress_indeterminate = True
            self.progress_timer = GLib.timeout_add(120, self.pulse_progress)

            self.status.set_text(message)

        else:
            if self.progress_timer is not None:
                GLib.source_remove(self.progress_timer)
                self.progress_timer = None
            self.progress.hide()

    def pulse_progress(self):
        if self.progress_indeterminate:
            self.progress.pulse()
        return GLib.SOURCE_CONTINUE

    def progress_changed(self, percentage):
        self.progress_indeterminate = not 0 <= percentage <= 100
        if 0 <= percentage <= 100:
            self.progress.set_fraction(percentage / 100)
            self.progress.set_text(f"{percentage}%")
        else:
            self.progress.pulse()
            self.progress.set_text("Working...")

    def show_error(self, message):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text="Package Store Error"
        )

        dialog.format_secondary_text(message)

        dialog.connect(
            "response",
            lambda dialog, _: dialog.destroy()
        )

        dialog.show()

    def confirm(self, title, description):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=title
        )

        dialog.format_secondary_text(description)

        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Continue", Gtk.ResponseType.OK)

        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        response = dialog.run()
        dialog.destroy()

        return response == Gtk.ResponseType.OK

    def clear_packages(self, page):
        package_list = self.pages[page]

        for child in package_list.get_children():
            package_list.remove(child)

        self.seen_packages.clear()

    def add_package(self, info, package_id, summary, flatpak=None):
        key = flatpak.key if flatpak else package_id
        if key in self.seen_packages:
            return

        self.seen_packages.add(key)

        if self.current_page == "updates":
            if flatpak:
                self.flatpak_updates.append(flatpak)
            else:
                self.update_ids.append(package_id)

        row = PackageRow(
            info,
            package_id,
            summary,
            self,
            flatpak
        )

        self.pages[self.current_page].add(row)
        row.show_all()

    def load_page(self, page):
        if self.busy:
            return

        self.current_page = page

        self.clear_packages(page)

        self.update_ids = []
        self.flatpak_updates = []
        self.update_all_button.hide()
        self.status.set_tooltip_text(None)

        self.search_entry.set_visible(page != "updates")

        query = self.search_entry.get_text().strip()

        filters = (
            FILTER_NEWEST |
            FILTER_ARCH |
            FILTER_APPLICATION
        )

        if page == "installed":
            filters |= FILTER_INSTALLED

        elif page == "explore":
            filters |= FILTER_NOT_INSTALLED

        self.set_busy(True, "Loading packages...")

        pending = int(self.pk is not None) + int(self.flatpak is not None)
        errors = []

        def finished():
            nonlocal pending
            pending -= 1
            if pending:
                return

            self.set_busy(False)
            count = len(self.seen_packages)
            status = f"{count} package{'s' if count != 1 else ''}"

            if page == "updates" and (self.update_ids or self.flatpak_updates):
                self.update_all_button.show()

            if errors:
                status += " · Some package sources could not be loaded."
                self.status.set_tooltip_text("\n\n".join(errors))

            elif page == "updates" and not count:
                status = "Your system is up to date."

            self.status.set_text(status)

            # Navigation may have changed during a transaction.
            visible = self.stack.get_visible_child_name()

            if visible != self.current_page:
                self.load_page(visible)

        if self.flatpak:
            def flatpak_finished(result, error):
                if error:
                    errors.append(f"Flatpak\n{error}")
                else:
                    refs, remote_errors = result
                    errors.extend(f"Flatpak · {message}" for message in remote_errors)
                    info = INFO_AVAILABLE if page == "explore" else INFO_INSTALLED
                    for ref in refs:
                        self.add_package(info, ref.ref, ref.description, ref)
                finished()

            self.run_flatpak(
                lambda: self.flatpak.load(page, query if page != "updates" else ""),
                flatpak_finished
            )

        if not self.pk:
            return

        def native_error(message):
            errors.append(f"PackageKit\n{message}")

        def native_finished(success):
            if not success and not any(message.startswith("PackageKit\n") for message in errors):
                native_error("Could not load packages.")
            finished()

        callbacks = {
            "on_package": self.add_package,
            "on_progress": self.progress_changed,
            "on_finished": native_finished,
            "on_error": native_error
        }

        if page == "updates":
            self.pk.transaction(
                "GetUpdates",
                GLib.Variant("(t)", (FILTER_NONE,)),
                **callbacks
            )

        elif query:
            self.pk.transaction(
                "SearchDetails",
                GLib.Variant(
                    "(tas)",
                    (filters, [query])
                ),
                **callbacks
            )

        else:
            self.pk.transaction(
                "GetPackages",
                GLib.Variant("(t)", (filters,)),
                **callbacks
            )

    @staticmethod
    def run_flatpak(operation, finished):
        def worker():
            try:
                result = operation()
            except Exception as error:
                logging.debug("Flatpak operation failed", exc_info=True)
                GLib.idle_add(finished, None, str(error) or type(error).__name__)
            else:
                GLib.idle_add(finished, result, None)

        Thread(target=worker, daemon=True).start()

    def run_action(self, method, parameters, message, flatpak_action=None, *, refresh=False):
        if self.busy:
            return

        self.set_busy(True, message)
        errors = []
        pending = int(method is not None) + int(flatpak_action is not None)

        def finished():
            nonlocal pending
            pending -= 1
            if pending:
                return

            self.set_busy(False)
            if refresh and errors:
                self.status.set_text("Could not refresh all repositories.")
            else:
                self.load_page(self.stack.get_visible_child_name())
            if errors:
                self.show_error("\n\n".join(errors))

        def flatpak_finished(result, error):
            if error:
                errors.append(f"Flatpak\n{error}")
            finished()

        def native_finished(success):
            if not success and not any(error.startswith("PackageKit\n") for error in errors):
                errors.append("PackageKit\nTransaction failed.")
            if flatpak_action:
                self.progress.set_fraction(0)
                self.progress.set_text(message)
                self.progress_indeterminate = True
            if flatpak_action and not refresh:
                self.run_flatpak(flatpak_action, flatpak_finished)
            finished()

        if flatpak_action and (refresh or not method):
            self.run_flatpak(flatpak_action, flatpak_finished)
        if method:
            self.pk.transaction(
                method,
                parameters,
                on_progress=None if refresh and flatpak_action else self.progress_changed,
                on_finished=native_finished,
                on_error=lambda error: errors.append(f"PackageKit\n{error}")
            )

    def package_action(self, row):
        if self.busy:
            return

        if row.flatpak:
            ref = row.flatpak
            if self.current_page == "updates":
                action, args, message = "update", (ref.ref,), f"Updating {row.name}..."
            elif row.installed:
                if not self.confirm(
                    f"Remove {row.name}?",
                    "This will uninstall the selected Flatpak application."
                ):
                    return
                action, args, message = "uninstall", (ref.ref,), f"Removing {row.name}..."
            else:
                action = "install"
                args = ref.remote, ref.ref
                message = f"Installing {row.name}..."

            self.run_action(
                None, None, message,
                lambda: self.flatpak.transact(action, ref.scope, *args)
            )
            return

        package_ids = [row.package_id]

        if self.current_page == "updates":
            self.run_action(
                "UpdatePackages",
                GLib.Variant(
                    "(tas)",
                    (FLAG_NONE, package_ids)
                ),
                f"Updating {row.name}..."
            )

        elif row.installed:
            if not self.confirm(
                f"Remove {row.name}?",
                "This will uninstall the selected package."
            ):
                return

            self.run_action(
                "RemovePackages",
                GLib.Variant(
                    "(tasbb)",
                    (
                        FLAG_NONE,
                        package_ids,
                        False,  # Allow dependent package removal
                        False   # Automatically remove dependencies
                    )
                ),
                f"Removing {row.name}..."
            )

        else:
            self.run_action(
                "InstallPackages",
                GLib.Variant(
                    "(tas)",
                    (FLAG_NONE, package_ids)
                ),
                f"Installing {row.name}..."
            )

    def update_all(self, button):
        count = len(self.update_ids) + len(self.flatpak_updates)
        if not count or self.busy:
            return

        if not self.confirm(
            "Install all updates?",
            f"{count} packages will be updated."
        ):
            return

        refs_by_scope = defaultdict(list)
        for ref in self.flatpak_updates:
            refs_by_scope[ref.scope].append(ref.ref)

        def update_flatpaks():
            errors = []
            for scope, refs in refs_by_scope.items():
                try:
                    self.flatpak.transact("update", scope, *refs)
                except (OSError, RuntimeError) as error:
                    errors.append(f"{scope}\n{error}")
            if errors:
                raise RuntimeError("\n\n".join(errors))

        self.run_action(
            "UpdatePackages" if self.update_ids else None,
            GLib.Variant("(tas)", (FLAG_NONE, list(self.update_ids))),
            "Installing updates...",
            update_flatpaks if refs_by_scope else None
        )

    def refresh_cache(self, button):
        self.run_action(
            "RefreshCache" if self.pk else None,
            GLib.Variant("(b)", (True,)),
            "Refreshing repositories...",
            self.flatpak.refresh if self.flatpak else None,
            refresh=True
        )


class StoreApplication(Gtk.Application):
    def __init__(self):
        super().__init__(
            application_id="org.example.PackageStore",
            flags=Gio.ApplicationFlags.FLAGS_NONE
        )

    def do_activate(self):
        window = self.get_active_window()

        if window is not None:
            window.present()
            return

        try:
            window = StoreWindow(self)
            window.present()

        except GLib.Error as error:
            dialog = Gtk.MessageDialog(
                modal=True,
                message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.CLOSE,
                text="Could not connect to PackageKit"
            )

            dialog.format_secondary_text(error.message)
            dialog.run()
            dialog.destroy()

            self.quit()


if __name__ == "__main__":
    Handy.init()

    app = StoreApplication()
    app.run(None)
