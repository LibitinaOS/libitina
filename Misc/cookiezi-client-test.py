#!/usr/bin/env python3
# Cookiezi - casting protocol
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

import json
import threading
import socket
import time

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
import gi

gi.require_version("Gtk", "3.0")

from gi.repository import Gtk, GLib
from zeroconf import Zeroconf, ServiceBrowser, ServiceListener


SERVICE_TYPE = "_cookiezi._tcp.local."
DEFAULT_PORT = 17217
POLL_INTERVAL = 1000


class CookieziDiscovery(ServiceListener):

    def __init__(self, window):
        self.window = window

    def add_service(self, zc, service_type, name):
        self.update_service(zc, service_type, name)

    def update_service(self, zc, service_type, name):
        info = zc.get_service_info(service_type, name)

        if not info:
            return

        addresses = info.parsed_addresses()

        if not addresses:
            return

        address = next(
            (addr for addr in addresses if ":" not in addr),
            addresses[0]
        )

        if ":" in address:
            address = f"[{address}]"

        device_name = info.properties.get(
            b"name",
            name.encode()
        ).decode(errors="replace")

        url = f"http://{address}:{info.port}"

        GLib.idle_add(
            self.window.add_device,
            name,
            device_name,
            url
        )

    def remove_service(self, zc, service_type, name):
        GLib.idle_add(
            self.window.remove_device,
            name
        )


class CookieziWindow(Gtk.Window):

    def __init__(self):
        super().__init__(title="Cookiezi Test Client")

        self.set_default_size(760, 780)
        self.set_border_width(16)

        self.executor = ThreadPoolExecutor(max_workers=1)

        self.server = None
        self.devices = {}
        self.busy = False
        self.polling = False
        self.closing = False
        self.updating_controls = False
        self.last_status = {}

        self.zeroconf = None
        self.browser = None

        self.connect("destroy", self.on_destroy)

        self.build_ui()

        self.start_discovery()

        self.poll_timer = GLib.timeout_add(
            POLL_INTERVAL,
            self.poll_status
        )

    # --------------------------------------------------
    # UI construction
    # --------------------------------------------------

    def build_ui(self):
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title("Cookiezi")
        header.set_subtitle("Receiver Test Client")

        self.set_titlebar(header)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(
            Gtk.PolicyType.NEVER,
            Gtk.PolicyType.AUTOMATIC
        )

        self.add(scroll)

        root = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12
        )

        scroll.add(root)

        self.build_connection(root)
        self.build_media(root)
        self.build_playback(root)
        self.build_status(root)
        self.build_log(root)

        self.statusbar = Gtk.Label(
            label="Not connected",
            xalign=0
        )

        self.statusbar.get_style_context().add_class(
            "dim-label"
        )

        root.pack_start(
            self.statusbar, False, False, 0
        )

        self.set_connected(False)

    def section(self, root, title):
        frame = Gtk.Frame(label=title)

        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8
        )

        box.set_border_width(12)

        frame.add(box)
        root.pack_start(frame, False, False, 0)

        return box

    def button(self, label, callback, *args):
        button = Gtk.Button(label=label)
        button.connect("clicked", callback, *args)
        return button

    def build_connection(self, root):
        box = self.section(root, "Receiver")

        discovery_row = Gtk.Box(spacing=8)

        self.device_combo = Gtk.ComboBoxText()
        self.device_combo.set_hexpand(True)

        self.device_combo.connect(
            "changed",
            self.on_device_selected
        )

        discovery_row.pack_start(
            self.device_combo, True, True, 0
        )

        discovery_row.pack_start(
            self.button("Rescan", self.on_rescan),
            False, False, 0
        )

        box.pack_start(
            discovery_row, False, False, 0
        )

        connection_row = Gtk.Box(spacing=8)

        self.address_entry = Gtk.Entry()
        self.address_entry.set_placeholder_text(
            "http://192.168.1.100:17217"
        )

        self.address_entry.set_text(
            f"http://localhost:{DEFAULT_PORT}"
        )

        self.address_entry.connect(
            "activate",
            self.on_connect
        )

        connection_row.pack_start(
            self.address_entry, True, True, 0
        )

        self.connect_button = self.button(
            "Connect",
            self.on_connect
        )

        self.connect_button.get_style_context().add_class(
            "suggested-action"
        )

        connection_row.pack_start(
            self.connect_button, False, False, 0
        )

        box.pack_start(
            connection_row, False, False, 0
        )

        self.device_info = Gtk.Label(
            label="No receiver connected",
            xalign=0
        )

        self.device_info.set_line_wrap(True)
        self.device_info.set_selectable(True)

        box.pack_start(
            self.device_info, False, False, 0
        )

    def build_media(self, root):
        self.media_box = self.section(root, "Cast Media")

        url_row = Gtk.Box(spacing=8)

        self.url_entry = Gtk.Entry()
        self.url_entry.set_placeholder_text(
            "https://example.com/video.mp4"
        )

        self.url_entry.connect(
            "activate",
            self.on_cast
        )

        url_row.pack_start(
            self.url_entry, True, True, 0
        )

        url_row.pack_start(
            self.button("Cast URL", self.on_cast),
            False, False, 0
        )

        self.media_box.pack_start(
            url_row, False, False, 0
        )

        upload_row = Gtk.Box(spacing=8)

        self.file_chooser = Gtk.FileChooserButton(
            title="Select media"
        )

        self.file_chooser.set_action(
            Gtk.FileChooserAction.OPEN
        )

        media_filter = Gtk.FileFilter()
        media_filter.set_name("Media files")

        for mime in ("video/*", "audio/*", "image/*"):
            media_filter.add_mime_type(mime)

        self.file_chooser.add_filter(media_filter)

        all_filter = Gtk.FileFilter()
        all_filter.set_name("All files")
        all_filter.add_pattern("*")

        self.file_chooser.add_filter(all_filter)

        upload_row.pack_start(
            self.file_chooser, True, True, 0
        )

        upload_row.pack_start(
            self.button("Upload", self.on_upload),
            False, False, 0
        )

        self.media_box.pack_start(
            upload_row, False, False, 0
        )

    def build_playback(self, root):
        self.playback_box = self.section(
            root, "Playback Controls"
        )

        controls = Gtk.Box(
            spacing=6,
            homogeneous=True
        )

        for label, endpoint in (
            ("Pause", "/pause"),
            ("Resume", "/unpause"),
            ("Stop", "/stop")
        ):
            button = self.button(
                label,
                self.on_command,
                endpoint
            )

            if endpoint == "/stop":
                button.get_style_context().add_class(
                    "destructive-action"
                )

            controls.pack_start(
                button, True, True, 0
            )

        self.playback_box.pack_start(
            controls, False, False, 0
        )

        seek_row = Gtk.Box(
            spacing=6,
            homogeneous=True
        )

        for seconds in (-30, -10, 10, 30):
            label = f"{seconds:+d}s"

            seek_row.pack_start(
                self.button(
                    label,
                    self.on_relative_seek,
                    seconds
                ),
                True, True, 0
            )

        self.playback_box.pack_start(
            seek_row, False, False, 0
        )

        absolute_row = Gtk.Box(spacing=8)

        absolute_row.pack_start(
            Gtk.Label(label="Seek to (seconds):"),
            False, False, 0
        )

        self.seek_spin = Gtk.SpinButton.new_with_range(
            0, 864000, 1
        )

        self.seek_spin.set_digits(2)

        absolute_row.pack_start(
            self.seek_spin, True, True, 0
        )

        absolute_row.pack_start(
            self.button("Seek", self.on_absolute_seek),
            False, False, 0
        )

        self.playback_box.pack_start(
            absolute_row, False, False, 0
        )

        volume_row = Gtk.Box(spacing=8)

        volume_row.pack_start(
            Gtk.Label(label="Volume:"),
            False, False, 0
        )

        self.volume_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL,
            0, 100, 1
        )

        self.volume_scale.set_value(100)
        self.volume_scale.set_digits(0)
        self.volume_scale.set_hexpand(True)

        volume_row.pack_start(
            self.volume_scale, True, True, 0
        )

        volume_row.pack_start(
            self.button("Apply", self.on_volume),
            False, False, 0
        )

        self.playback_box.pack_start(
            volume_row, False, False, 0
        )

    def build_status(self, root):
        box = self.section(root, "Playback Status")

        self.playback_label = Gtk.Label(
            label="Idle",
            xalign=0
        )

        self.playback_label.set_line_wrap(True)
        self.playback_label.set_selectable(True)

        box.pack_start(
            self.playback_label, False, False, 0
        )

        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(True)
        self.progress.set_text("No media")

        box.pack_start(
            self.progress, False, False, 0
        )

        self.status_label = Gtk.Label(xalign=0)
        self.status_label.set_selectable(True)
        self.status_label.set_line_wrap(True)

        box.pack_start(
            self.status_label, False, False, 0
        )

        row = Gtk.Box(spacing=8)

        self.auto_refresh = Gtk.CheckButton(
            label="Auto-refresh status"
        )

        self.auto_refresh.set_active(True)

        row.pack_start(
            self.auto_refresh, True, True, 0
        )

        row.pack_start(
            self.button("Refresh", self.on_refresh),
            False, False, 0
        )

        row.pack_start(
            self.button("Raw JSON", self.on_raw_status),
            False, False, 0
        )

        box.pack_start(row, False, False, 0)

    def build_log(self, root):
        box = self.section(root, "HTTP Debug Log")

        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_monospace(True)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)

        self.log_buffer = self.log_view.get_buffer()

        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(160)
        scroll.add(self.log_view)

        box.pack_start(scroll, True, True, 0)

        box.pack_start(
            self.button(
                "Clear Log",
                lambda *_: self.log_buffer.set_text("")
            ),
            False, False, 0
        )

    # --------------------------------------------------
    # Discovery
    # --------------------------------------------------

    def start_discovery(self):
        try:
            self.zeroconf = Zeroconf()

            self.listener = CookieziDiscovery(self)

            self.browser = ServiceBrowser(
                self.zeroconf,
                SERVICE_TYPE,
                self.listener
            )

            self.log(
                f"Discovering {SERVICE_TYPE}"
            )

        except Exception as error:
            self.log(f"Discovery error: {error}")

    def stop_discovery(self):
        if self.browser:
            self.browser.cancel()
            self.browser = None

        if self.zeroconf:
            self.zeroconf.close()
            self.zeroconf = None

    def on_rescan(self, *_):
        self.stop_discovery()

        self.devices.clear()
        self.device_combo.remove_all()

        self.start_discovery()

    def add_device(self, service_id, name, url):
        if self.closing:
            return False

        if service_id in self.devices:
            if self.devices[service_id] == (name, url):
                return False

            self.remove_device(service_id)

        self.devices[service_id] = (name, url)

        self.device_combo.append(
            service_id,
            f"{name} ({url})"
        )

        self.log(f"Discovered: {name} at {url}")

        if self.device_combo.get_active() == -1:
            self.device_combo.set_active(0)

        return False

    def remove_device(self, service_id):
        if service_id not in self.devices:
            return False

        model = self.device_combo.get_model()

        for index, row in enumerate(model):
            if row[1] == service_id:
                self.device_combo.remove(index)
                break

        del self.devices[service_id]

        self.log(f"Receiver removed: {service_id}")

        return False

    def on_device_selected(self, combo):
        service_id = combo.get_active_id()

        if service_id in self.devices:
            _, url = self.devices[service_id]
            self.address_entry.set_text(url)

    # --------------------------------------------------
    # HTTP API
    # --------------------------------------------------

    def normalize_address(self, address):
        address = address.strip()

        if not address:
            raise ValueError("Enter a receiver address")

        if "://" not in address:
            address = "http://" + address

        parsed = urlparse(address)

        if parsed.scheme not in ("http", "https"):
            raise ValueError("Invalid protocol")

        if not parsed.hostname:
            raise ValueError("Invalid hostname")

        port = parsed.port or DEFAULT_PORT
        host = parsed.hostname

        if ":" in host:
            host = f"[{host}]"

        return f"{parsed.scheme}://{host}:{port}"

    def request(
        self,
        method,
        endpoint,
        payload=None,
        filename=None,
        server=None,
        quiet=False
    ):
        server = server or self.server

        if not server:
            raise RuntimeError("Not connected")

        url = server + endpoint

        if not quiet:
            GLib.idle_add(
                self.log,
                f"> {method} {url}"
            )

            if payload is not None:
                GLib.idle_add(
                    self.log,
                    json.dumps(payload)
                )

        started = time.monotonic()

        if filename:
            with open(filename, "rb") as stream:
                response = requests.request(
                    method,
                    url,
                    files={
                        "file": (
                            Path(filename).name,
                            stream
                        )
                    },
                    timeout=(5, 300)
                )
        else:
            response = requests.request(
                method,
                url,
                json=payload,
                timeout=(5, 20)
            )

        elapsed = time.monotonic() - started

        try:
            data = response.json()
        except ValueError:
            data = {"response": response.text}

        if not quiet or not response.ok:
            GLib.idle_add(
                self.log,
                f"< HTTP {response.status_code} "
                f"({elapsed:.2f}s)\n"
                + json.dumps(data, indent=2)
            )

        if not response.ok:
            raise RuntimeError(
                data.get("error")
                or f"HTTP {response.status_code}"
            )

        if data.get("success") is False:
            raise RuntimeError(
                data.get("error", "Request failed")
            )

        return data

    def run_task(
        self,
        function,
        callback=None,
        description="Working...",
        refresh=False
    ):
        if self.busy or self.closing:
            return

        self.busy = True
        self.statusbar.set_text(description)

        self.connect_button.set_sensitive(False)
        self.media_box.set_sensitive(False)
        self.playback_box.set_sensitive(False)

        def worker():
            try:
                result = function()

                GLib.idle_add(
                    self.finish_task,
                    result,
                    callback,
                    None,
                    refresh
                )

            except Exception as error:
                GLib.idle_add(
                    self.finish_task,
                    None,
                    None,
                    str(error),
                    False
                )

        self.executor.submit(worker)

    def finish_task(
        self,
        result,
        callback,
        error,
        refresh
    ):
        if self.closing:
            return False

        self.busy = False

        self.connect_button.set_sensitive(True)
        self.set_connected(self.server is not None)

        if error:
            self.log(f"ERROR: {error}")
            self.statusbar.set_text(error)
            self.show_error(error)
            return False

        self.statusbar.set_text("Request completed")

        if callback:
            callback(result)

        if refresh:
            self.poll_status(force=True)

        return False

    # --------------------------------------------------
    # Connection
    # --------------------------------------------------

    def on_connect(self, *_):
        try:
            address = self.normalize_address(
                self.address_entry.get_text()
            )
        except ValueError as error:
            self.show_error(str(error))
            return

        def connect_receiver():
            return self.request(
                "GET",
                "/",
                server=address
            )

        def connected(data):
            self.server = address

            self.address_entry.set_text(address)

            capabilities = ", ".join(
                data.get("capabilities", [])
            )

            self.device_info.set_text(
                f"Name: {data.get('name', 'Unknown')}\n"
                f"Version: {data.get('version', '?')}\n"
                f"Player: {data.get('player', '?')}\n"
                f"Capabilities: {capabilities}"
            )

            self.set_connected(True)

            self.statusbar.set_text(
                f"Connected to {address}"
            )

            self.poll_status(force=True)

        self.run_task(
            connect_receiver,
            connected,
            description=f"Connecting to {address}..."
        )

    def set_connected(self, connected):
        self.media_box.set_sensitive(
            connected and not self.busy
        )

        self.playback_box.set_sensitive(
            connected and not self.busy
        )

    # --------------------------------------------------
    # Casting
    # --------------------------------------------------

    def on_cast(self, *_):
        url = self.url_entry.get_text().strip()

        if not url:
            self.show_error("Enter a media URL")
            return

        self.run_task(
            lambda: self.request(
                "POST",
                "/cast",
                payload={"url": url}
            ),
            description="Casting URL...",
            refresh=True
        )

    def on_upload(self, *_):
        filename = self.file_chooser.get_filename()

        if not filename:
            self.show_error("Select a file first")
            return

        self.run_task(
            lambda: self.request(
                "POST",
                "/upload",
                filename=filename
            ),
            description=f"Uploading {Path(filename).name}...",
            refresh=True
        )

    # --------------------------------------------------
    # Playback commands
    # --------------------------------------------------

    def on_command(self, button, endpoint):
        self.run_task(
            lambda: self.request(
                "POST",
                endpoint
            ),
            description=f"Sending {endpoint}...",
            refresh=True
        )

    def on_relative_seek(self, button, seconds):
        self.seek(seconds, "relative")

    def on_absolute_seek(self, *_):
        self.seek(
            self.seek_spin.get_value(),
            "absolute"
        )

    def seek(self, seconds, mode):
        self.run_task(
            lambda: self.request(
                "POST",
                "/seek",
                payload={
                    "seconds": seconds,
                    "mode": mode
                }
            ),
            description="Seeking...",
            refresh=True
        )

    def on_volume(self, *_):
        volume = self.volume_scale.get_value()

        self.run_task(
            lambda: self.request(
                "POST",
                "/volume",
                payload={"volume": volume}
            ),
            description=f"Setting volume to {volume:.0f}%...",
            refresh=True
        )

    # --------------------------------------------------
    # Status polling
    # --------------------------------------------------

    def poll_status(self, force=False):
        if self.closing:
            return False

        if not self.server or self.busy or self.polling:
            return True

        if not force and not self.auto_refresh.get_active():
            return True

        self.polling = True
        server = self.server

        def worker():
            try:
                data = self.request(
                    "GET",
                    "/status",
                    server=server,
                    quiet=not force
                )

                GLib.idle_add(
                    self.finish_poll,
                    server,
                    data,
                    None
                )

            except Exception as error:
                GLib.idle_add(
                    self.finish_poll,
                    server,
                    None,
                    str(error)
                )

        self.executor.submit(worker)

        return True

    def finish_poll(self, server, data, error):
        self.polling = False

        if self.closing or server != self.server:
            return False

        if error:
            self.statusbar.set_text(
                f"Status error: {error}"
            )

            if self.playback_label.get_text() != "Unavailable":
                self.log(f"Status error: {error}")

            self.playback_label.set_text("Unavailable")

            return False

        self.last_status = data
        self.update_status(data)

        if not self.busy:
            self.statusbar.set_text(
                f"Connected to {self.server}"
            )

        return False

    def on_refresh(self, *_):
        self.poll_status(force=True)

    @staticmethod
    def format_time(seconds):
        if seconds is None:
            return "--:--"

        seconds = max(0, int(seconds))

        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)

        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"

        return f"{minutes:02d}:{seconds:02d}"

    def update_status(self, data):
        if not data.get("playing"):
            self.playback_label.set_text("Idle")
            self.status_label.set_text("No active playback")
            self.progress.set_fraction(0)
            self.progress.set_text("No media")
            return

        paused = data.get("paused")

        if paused is True:
            state = "Paused"
        elif paused is False:
            state = "Playing"
        else:
            state = "Active"

        title = (
            data.get("title")
            or data.get("media")
            or "Unknown media"
        )

        self.playback_label.set_text(
            f"{state}: {title}"
        )

        position = data.get("position")
        duration = data.get("duration")
        volume = data.get("volume")

        position_text = self.format_time(position)
        duration_text = self.format_time(duration)

        if duration and position is not None:
            fraction = max(
                0,
                min(1, position / duration)
            )

            self.progress.set_fraction(fraction)
        else:
            self.progress.set_fraction(0)

        self.progress.set_text(
            f"{position_text} / {duration_text}"
        )

        volume_text = (
            f"{volume:.0f}%"
            if volume is not None
            else "Unknown"
        )

        self.status_label.set_text(
            f"Media: {data.get('media', 'Unknown')}\n"
            f"Position: {position_text}\n"
            f"Duration: {duration_text}\n"
            f"Volume: {volume_text}"
        )

    def on_raw_status(self, *_):
        if not self.server:
            self.show_error("Not connected")
            return

        def show_json(data):
            self.last_status = data

            dialog = Gtk.Dialog(
                title="Raw Status JSON",
                transient_for=self,
                flags=Gtk.DialogFlags.MODAL
            )

            dialog.add_button(
                "Close",
                Gtk.ResponseType.CLOSE
            )

            dialog.set_default_size(520, 340)

            view = Gtk.TextView()
            view.set_editable(False)
            view.set_monospace(True)

            view.get_buffer().set_text(
                json.dumps(data, indent=4)
            )

            scroll = Gtk.ScrolledWindow()
            scroll.add(view)

            dialog.get_content_area().pack_start(
                scroll, True, True, 8
            )

            dialog.show_all()
            dialog.run()
            dialog.destroy()

        self.run_task(
            lambda: self.request("GET", "/status"),
            show_json,
            description="Retrieving raw status..."
        )

    # --------------------------------------------------
    # Utilities
    # --------------------------------------------------

    def log(self, message):
        if self.closing:
            return False

        timestamp = time.strftime("%H:%M:%S")

        end = self.log_buffer.get_end_iter()

        self.log_buffer.insert(
            end,
            f"[{timestamp}] {message}\n"
        )

        mark = self.log_buffer.get_insert()

        self.log_buffer.place_cursor(
            self.log_buffer.get_end_iter()
        )

        self.log_view.scroll_mark_onscreen(mark)

        return False

    def show_error(self, message):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text="Cookiezi request failed"
        )

        dialog.format_secondary_text(message)

        dialog.run()
        dialog.destroy()

    def on_destroy(self, *_):
        self.closing = True

        if self.poll_timer:
            GLib.source_remove(self.poll_timer)

        self.stop_discovery()

        self.executor.shutdown(
            wait=False,
            cancel_futures=True
        )

        Gtk.main_quit()


def main():
    window = CookieziWindow()
    window.show_all()

    Gtk.main()


if __name__ == "__main__":
    main()