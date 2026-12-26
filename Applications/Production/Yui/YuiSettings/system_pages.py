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

"""Native preference groups for audio, power, the clock, and text input."""

from datetime import datetime
import threading

from gi.repository import Gio, GLib, Gtk
from settings_i18n import tr

import system_backend as backend
from settings import format_clock_time, load_config, set_clock_format, set_clock_show_seconds
from velocity import get_choice
from service_page import (
    PreferencesPage, ServicePage, action_row, choice_row, confirm, field, form,
    group, present_dialog, switch_row,
)


class VolumeSlider(Gtk.Scale):
    """Coalesce slider edits without rebuilding the page or blocking a drag."""

    def __init__(self, page, node):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL,
                         adjustment=Gtk.Adjustment(value=min(node["volume"], 100), lower=0, upper=100,
                                                   step_increment=1, page_increment=5))
        self.set_digits(0)
        self.set_value_pos(Gtk.PositionType.RIGHT)
        self._page, self._node = page, node["id"]
        self._latest = int(self.get_value())
        self._timer, self._writing, self._alive, self._pending = None, False, True, False
        self.connect("value-changed", self._changed)
        self.connect("destroy", self._destroyed)

    def _changed(self, *_):
        self._latest = int(self.get_value())
        self._pending = True
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(180, self._commit)

    def _commit(self):
        self._timer = None
        if self._writing or not self._pending:
            return False
        value = self._latest
        self._writing, self._pending = True, False

        def write():
            error = ""
            try:
                backend.run("wpctl", "set-volume", self._node, f"{value}%", "--limit", "1.0")
            except backend.ServiceError as exc:
                error = str(exc)
            GLib.idle_add(done, error)

        def done(error):
            self._writing = False
            if error and self._page._alive:
                self._page.status.set_text(error)
            if self._pending:
                self._commit()
            return False

        threading.Thread(target=write, daemon=True).start()
        return False

    def _destroyed(self, *_):
        # Flush an edit if the user leaves immediately after moving the slider.
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        if self._pending and not self._writing:
            self._commit()
        self._alive = False


class AudioPage(ServicePage):
    def load(self):
        return backend.audio_snapshot()

    def render(self, nodes):
        for kind in ("Output", "Input"):
            devices = group(self.body, tr(kind))
            matching = [node for node in nodes if node["kind"] == kind]
            if not matching:
                action_row(devices, tr("No output devices") if kind == "Output" else tr("No input devices"), icon="audio-speakers-symbolic" if kind == "Output" else "audio-input-microphone-symbolic")
                continue
            selected = next((node for node in matching if node.get("default")), matching[0])
            choice_row(devices, tr("Device"), [(node["id"], node["name"]) for node in matching], selected["id"],
                       lambda value: self.perform(lambda: backend.run("wpctl", "set-default", value)))
            field(devices, tr("Volume"), VolumeSlider(self, selected))
            switch_row(devices, tr("Mute microphone") if kind == "Input" else tr("Mute output"), selected["muted"],
                       lambda active, device=selected["id"]: self.perform(
                           lambda: backend.run("wpctl", "set-mute", device, "1" if active else "0")))


BATTERY_STATES = {0: tr("Unknown"), 1: tr("Charging"), 2: tr("Discharging"), 3: tr("Empty"), 4: tr("Fully charged"),
                  5: tr("Pending charge"), 6: tr("Pending discharge")}


class PowerPage(ServicePage):
    def load(self):
        return backend.power_snapshot()

    def render(self, data):
        batteries = group(self.body, tr("Battery"))
        for battery in data["batteries"]:
            percent = battery.get("Percentage", 0)
            level = Gtk.LevelBar(value=percent / 100)
            level.set_size_request(84, -1)
            action_row(batteries, battery.get("Model") or tr("Battery"),
                       f"{percent:.0f}% · {BATTERY_STATES.get(battery.get('State'), BATTERY_STATES[0])}",
                       "battery-symbolic", lambda battery=battery: self._details(battery), level)
            if battery.get("ChargeThresholdSupported"):
                end = battery.get("ChargeEndThreshold", 0)
                subtitle = tr("Stops charging at {percent}%").format(percent=end) if 0 < end < 100 else ""
                switch_row(batteries, tr("Charge limiter"), battery.get("ChargeThresholdEnabled", False),
                           lambda enabled, path=battery["path"]: self.perform(
                               lambda: backend.set_battery_charge_limit(path, enabled)),
                           subtitle=subtitle)
        if not data["batteries"]:
            action_row(batteries, tr("Battery information unavailable") if data["battery_error"] else tr("No battery"),
                       data["battery_error"], "battery-missing-symbolic")
        modes = group(self.body, tr("Power"))
        if data["profiles"]:
            choice_row(modes, tr("Power mode"), [(name, tr(name.replace("-", " ").capitalize())) for name in data["profiles"]],
                       data["active"], lambda value: self.perform(lambda: backend.set_power_profile(value)))
        else:
            action_row(modes, tr("Power modes unavailable"), data["profile_error"])
        action_row(modes, tr("Suspend…"), icon="system-suspend-symbolic", callback=self._suspend)

    def _details(self, battery):
        page = PreferencesPage()
        rows = group(page.body)
        action_row(rows, tr("Battery health"), tr("{capacity:.0f}% of original capacity").format(capacity=battery.get("Capacity", 0)))
        seconds = battery.get("TimeToEmpty") or battery.get("TimeToFull")
        if seconds:
            action_row(rows, tr("Time until full") if battery.get("TimeToFull") else tr("Time remaining"),
                       tr("{hours}h {minutes}m").format(hours=seconds // 3600, minutes=seconds % 3600 // 60))
        for key, title in (("Vendor", tr("Manufacturer")), ("Model", tr("Model")), ("Serial", tr("Serial number"))):
            if battery.get(key):
                action_row(rows, title, battery[key])
        present_dialog(self, tr("Battery details"), page, height=380)

    def _suspend(self):
        if confirm(self, tr("Suspend this device?"), tr("The system will sleep until you wake it.")):
            self.perform(lambda: backend.dbus_call(
                "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                "Suspend", "(b)", (True,)))


class DateTimePage(ServicePage):
    CLOCK_FORMAT_CHOICES = (("24h", tr("24-hour")), ("12h", tr("12-hour")))

    def __init__(self):
        self._zones = None
        super().__init__()
        config = load_config()
        self._clock_format = config["clock_format"]
        self._manual_date_row = None
        # Keep the display preference available when the time service is unavailable.
        preferences = self.body.get_parent()
        display = group(preferences)
        preferences.reorder_child(display, 0)
        self._clock_format_row = choice_row(
            display, tr("Time format"), self.CLOCK_FORMAT_CHOICES,
            active=self._clock_format, changed=self._on_clock_format_changed,
        )

        if get_choice("yuisettings_enable_timedate_seconds") == "enabled":
            self._show_seconds = config["clock_show_seconds"]
            self._seconds_switch = switch_row(
                display, tr("Show seconds"), self._show_seconds, self._on_seconds_changed,
            )

    def _on_seconds_changed(self, enabled):
        if enabled == self._show_seconds:
            return
        try:
            set_clock_show_seconds(enabled)
        except (OSError, ValueError) as exc:
            self._seconds_switch.set_active(self._show_seconds)
            dialog = Gtk.MessageDialog(
                transient_for=self.get_toplevel(), modal=True, message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.CLOSE, text="Could not save the clock preference.",
            )
            dialog.format_secondary_text(str(exc))
            dialog.connect("response", lambda widget, *_: widget.destroy())
            dialog.show()
            return
        self._show_seconds = enabled

    def _on_clock_format_changed(self, clock_format):
        if clock_format is None or clock_format == self._clock_format:
            return
        try:
            set_clock_format(clock_format)
        except (OSError, ValueError) as exc:
            self._clock_format_row.set_selected_index(0 if self._clock_format == "24h" else 1)
            dialog = Gtk.MessageDialog(
                transient_for=self.get_toplevel(), modal=True, message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.CLOSE, text="Could not save the time format.",
            )
            dialog.format_secondary_text(str(exc))
            dialog.connect("response", lambda widget, *_: widget.destroy())
            dialog.show()
            return
        self._clock_format = clock_format
        if self._manual_date_row is not None:
            self._manual_date_row.set_subtitle(self._date_time_summary())

    def _date_time_summary(self):
        now = datetime.now().astimezone()
        return now.strftime("%A, %d %B %Y") + " · " + format_clock_time(now, self._clock_format)

    def load(self):
        data = backend.clock_snapshot()
        if self._zones is None:
            self._zones = backend.run("timedatectl", "list-timezones").splitlines()
        return data

    def render(self, data):
        clock = group(self.body)
        automatic = switch_row(clock, tr("Automatic date & time"), data.get("NTP") == "yes",
                               lambda active: self.perform(lambda: backend.set_clock("SetNTP", "(bb)", active)),
                               tr("Synchronized") if data.get("NTPSynchronized") == "yes" else "")
        automatic.set_sensitive(data.get("CanNTP") == "yes")
        self._manual_date_row = action_row(clock, tr("Date & time"), self._date_time_summary(),
                                           "preferences-system-time-symbolic", self._manual)
        self._manual_date_row.set_sensitive(data.get("NTP") != "yes")
        action_row(group(self.body), tr("Time zone"), data.get("Timezone", tr("Unknown")).replace("_", " "),
                   "find-location-symbolic", lambda: self._timezone(data.get("Timezone", "")))

    def _timezone(self, current):
        entry = Gtk.Entry(text=current)
        completion = Gtk.EntryCompletion()
        model = Gtk.ListStore(str)
        for name in self._zones:
            model.append([name])
        completion.set_model(model)
        completion.set_text_column(0)
        entry.set_completion(completion)
        values = form(self, tr("Time zone"), [(tr("Time zone"), entry)])
        if values:
            name = values[0].strip()
            if name not in self._zones:
                self.status.set_text(tr("Choose a valid time zone from the suggestions."))
                return
            self.perform(lambda: backend.set_clock("SetTimezone", "(sb)", name))

    def _manual(self):
        values = form(self, tr("Set date & time"), [
            (tr("Local date and time"), Gtk.Entry(text=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))),
        ])
        if not values:
            return
        try:
            microseconds = int(datetime.strptime(values[0], "%Y-%m-%d %H:%M:%S").timestamp() * 1_000_000)
        except (ValueError, OverflowError):
            self.status.set_text(tr("Enter a valid date and time as YYYY-MM-DD HH:MM:SS."))
            return
        self.perform(lambda: backend.set_clock("SetTime", "(xbb)", microseconds, False))


class AccessibilityPage(PreferencesPage):
    def __init__(self):
        super().__init__()
        self._settings = []
        source = Gio.SettingsSchemaSource.get_default()
        schema = source.lookup("org.gnome.desktop.interface", True) if source else None
        if schema is None:
            action_row(group(self.body), tr("Text preferences unavailable"), tr("Install gsettings-desktop-schemas"))
            return
        settings = Gio.Settings.new_full(schema, None, None)
        self._settings.append(settings)
        text = group(self.body, tr("Text"))
        if schema.has_key("font-name"):
            row = action_row(text, tr("Interface font"), callback=lambda: self._choose_font(settings))
            settings.bind("font-name", row, "subtitle", Gio.SettingsBindFlags.GET)
            row.set_sensitive(settings.is_writable("font-name"))
        if schema.has_key("text-scaling-factor"):
            scale = Gtk.SpinButton.new_with_range(0.75, 3.0, 0.05)
            scale.set_digits(2)
            settings.bind("text-scaling-factor", scale, "value", Gio.SettingsBindFlags.DEFAULT)
            field(text, tr("Text scaling"), scale)
        interaction = group(self.body, tr("Pointer & interaction"))
        for key, title in (("enable-animations", tr("Interface animations")), ("cursor-blink", tr("Blink text cursor"))):
            if schema.has_key(key):
                widget = switch_row(interaction, title, False)
                settings.bind(key, widget, "active", Gio.SettingsBindFlags.DEFAULT)
        if schema.has_key("cursor-size"):
            size = Gtk.SpinButton.new_with_range(16, 96, 4)
            settings.bind("cursor-size", size, "value", Gio.SettingsBindFlags.DEFAULT)
            field(interaction, tr("Pointer size"), size)

    def _choose_font(self, settings):
        dialog = Gtk.FontChooserDialog(title=tr("Interface font"), transient_for=self.get_toplevel(), modal=True)
        dialog.set_font(settings.get_string("font-name"))
        if dialog.run() == Gtk.ResponseType.OK:
            settings.set_string("font-name", dialog.get_font())
        dialog.destroy()
