
#!/usr/bin/env python3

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
        def report_error(message):
            if on_error:
                on_error(message)

        def created(proxy, result):
            try:
                path = proxy.call_finish(result).unpack()[0]

                tx = Gio.DBusProxy.new_sync(
                    self.bus,
                    Gio.DBusProxyFlags.NONE,
                    None,
                    PK_SERVICE,
                    path,
                    PK_TRANSACTION,
                    None
                )

                self.transactions[path] = tx
                errors = []

                def signal_received(proxy, sender, signal, params):
                    values = params.unpack()

                    if signal == "Package":
                        info, package_id, summary = values

                        if on_package:
                            on_package(info, package_id, summary)

                    elif signal == "ErrorCode":
                        code, message = values
                        errors.append(message)
                        report_error(message)

                    elif signal == "Finished":
                        exit_code, runtime = values

                        self.transactions.pop(path, None)

                        if on_finished:
                            on_finished(
                                exit_code == 1 and not errors
                            )

                def properties_changed(proxy, changed, invalidated):
                    properties = changed.unpack()

                    if "Percentage" in properties:
                        percentage = properties["Percentage"]

                        if on_progress:
                            on_progress(percentage)

                def method_called(proxy, result):
                    try:
                        proxy.call_finish(result)

                    except GLib.Error as error:
                        self.transactions.pop(path, None)
                        report_error(error.message)

                        if on_finished:
                            on_finished(False)

                tx.connect("g-signal", signal_received)

                tx.connect(
                    "g-properties-changed",
                    properties_changed
                )

                tx.call(
                    method,
                    parameters,
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None,
                    method_called
                )

            except GLib.Error as error:
                report_error(error.message)

                if on_finished:
                    on_finished(False)

        self.proxy.call(
            "CreateTransaction",
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            created
        )


class PackageRow(Gtk.ListBoxRow):
    def __init__(self, info, package_id, summary, window):
        super().__init__()

        self.info = info
        self.package_id = package_id

        parts = package_id.split(";")

        self.name = parts[0]
        self.version = parts[1] if len(parts) > 1 else ""
        self.arch = parts[2] if len(parts) > 2 else ""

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
            label=f"{self.version} · {self.arch}",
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

        self.pk = PackageKit()

        self.busy = False
        self.current_page = "explore"
        self.update_ids = []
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

            self.status.set_text(message)

        else:
            self.progress.hide()

    def progress_changed(self, percentage):
        if 0 <= percentage <= 100:
            self.progress.set_fraction(percentage / 100)
            self.progress.set_text(f"{percentage}%")
        else:
            self.progress.pulse()
            self.progress.set_text("Working...")

    def show_error(self, message):
        self.status.set_text("An error occurred")

        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text="PackageKit Error"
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

    def add_package(self, info, package_id, summary):
        if package_id in self.seen_packages:
            return

        self.seen_packages.add(package_id)

        if self.current_page == "updates":
            self.update_ids.append(package_id)

        row = PackageRow(
            info,
            package_id,
            summary,
            self
        )

        self.pages[self.current_page].add(row)
        row.show_all()

    def load_page(self, page):
        if self.busy:
            return

        self.current_page = page

        self.clear_packages(page)

        self.update_ids = []
        self.update_all_button.hide()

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

        def finished(success):
            self.set_busy(False)

            if success:
                count = len(self.seen_packages)

                self.status.set_text(
                    f"{count} package{'s' if count != 1 else ''}"
                )

                if page == "updates" and self.update_ids:
                    self.update_all_button.show()

                elif page == "updates":
                    self.status.set_text("Your system is up to date.")

            else:
                self.status.set_text("Could not load packages.")

            # Navigation may have changed during a transaction.
            visible = self.stack.get_visible_child_name()

            if visible != self.current_page:
                self.load_page(visible)

        callbacks = {
            "on_package": self.add_package,
            "on_progress": self.progress_changed,
            "on_finished": finished,
            "on_error": self.show_error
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

    def run_action(self, method, parameters, message):
        if self.busy:
            return

        self.set_busy(True, message)

        def finished(success):
            self.set_busy(False)

            if success:
                self.status.set_text("Transaction completed.")
                self.load_page(
                    self.stack.get_visible_child_name()
                )

            else:
                self.status.set_text("Transaction failed.")

        self.pk.transaction(
            method,
            parameters,
            on_progress=self.progress_changed,
            on_finished=finished,
            on_error=self.show_error
        )

    def package_action(self, row):
        if self.busy:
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
        if not self.update_ids or self.busy:
            return

        if not self.confirm(
            "Install all updates?",
            f"{len(self.update_ids)} packages will be updated."
        ):
            return

        self.run_action(
            "UpdatePackages",
            GLib.Variant(
                "(tas)",
                (FLAG_NONE, list(self.update_ids))
            ),
            "Installing system updates..."
        )

    def refresh_cache(self, button):
        self.run_action(
            "RefreshCache",
            GLib.Variant("(b)", (True,)),
            "Refreshing repositories..."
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
