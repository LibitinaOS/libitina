"""GTK 3 device picker and HTTP client for Cookiezi receivers.

Copy this module alongside an application. Call pick_device(parent) on the
GTK thread, then use run_async() to send media without blocking the interface.
Device discovery requires python-zeroconf.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.client import HTTPConnection
from itertools import chain
import json
from os import fstat
from pathlib import Path
from threading import Event, Lock, Thread
from uuid import uuid4

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib, Gtk

SERVICE_TYPE = "_cookiezi._tcp.local."
PROTOCOL_VERSION = "1.0"


class CastError(RuntimeError):
    """A Cookiezi receiver or discovery operation failed."""


@dataclass(frozen=True)
class PlaybackStatus:
    active: bool
    paused: bool
    position: float | None
    duration: float | None
    volume: float | None


@dataclass(frozen=True)
class Device:
    name: str
    address: str
    port: int
    version: str = PROTOCOL_VERSION

    def _request(self, method, endpoint, body=None, headers=None):
        if self.version != PROTOCOL_VERSION:
            raise CastError(f"{self.name} uses unsupported Cookiezi protocol version {self.version}.")
        connection = HTTPConnection(self.address, self.port, timeout=30)
        try:
            connection.request(method, endpoint, body, headers or {})
            response = connection.getresponse()
            try:
                result = json.loads(response.read(65536))
            except (UnicodeError, ValueError) as error:
                raise CastError(f"{self.name} returned an invalid response (HTTP {response.status}).") from error
            if not isinstance(result, dict):
                raise CastError(f"{self.name} returned an invalid response.")
            if response.status != 200 or (method == "POST" and result.get("success") is not True):
                raise CastError(result.get("error") or f"{self.name} returned HTTP {response.status}.")
            return result
        finally:
            connection.close()

    def cast_file(self, path):
        """Upload a local file in chunks and start playback on this device."""
        path = Path(path)
        boundary = uuid4().hex
        # Keep the filename and extension while preventing multipart header injection.
        filename = "".join(char if char.isprintable() and char not in '"\\' else "_"
                           for char in path.name)
        prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                  f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        suffix = f"\r\n--{boundary}--\r\n".encode()
        with path.open("rb") as stream:
            size = fstat(stream.fileno()).st_size
            chunks = iter(lambda: stream.read(256 * 1024), b"")
            self._request("POST", "/upload", chain((prefix,), chunks, (suffix,)), {
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(prefix) + size + len(suffix)),
            })

    def cast_url(self, url):
        """Ask this device to play an HTTP or HTTPS media URL."""
        self._command("/cast", url=url)

    def _command(self, endpoint, **fields):
        self._request("POST", endpoint, json.dumps(fields).encode(),
                      {"Content-Type": "application/json"})

    def set_paused(self, paused):
        self._command("/pause" if paused else "/unpause")

    def seek(self, seconds):
        self._command("/seek", seconds=seconds, mode="absolute")

    def set_volume(self, level):
        """Set the volume on a scale of 0 to 1."""
        self._command("/volume", volume=level * 100)

    def status(self):
        """Return playback times in seconds and volume on a scale of 0 to 1."""
        result = self._request("GET", "/status")
        volume = result.get("volume")
        return PlaybackStatus(active=result.get("playing") is True,
                              paused=result.get("paused") is True,
                              position=result.get("position"), duration=result.get("duration"),
                              volume=volume / 100 if volume is not None else None)

    def stop(self):
        """Stop playback on this device."""
        self._command("/stop")


class CastSession:
    """Run commands for one device in order, with callbacks on GTK's main loop."""

    def __init__(self, device):
        self.device = device
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cookiezi")

    def submit(self, operation, callback):
        """Call operation(device) off-thread, then callback(result, error) in GTK."""
        return run_async(lambda: operation(self.device), callback, executor=self._executor)

    def close(self, *, cancel_pending=True):
        """Release the worker, optionally letting queued commands finish."""
        self._executor.shutdown(wait=False, cancel_futures=cancel_pending)


def discover_devices(wait=2):
    """Return currently advertised Cookiezi devices. Run off the GTK thread."""
    try:
        from zeroconf import IPVersion, ServiceBrowser, Zeroconf
    except ImportError as error:
        raise CastError("Install python-zeroconf to discover Cookiezi devices.") from error

    class Listener:
        def __init__(self):
            self.names = set()
            self.lock = Lock()

        def add_service(self, zeroconf, service_type, name):
            with self.lock:
                self.names.add(name)

        update_service = add_service

        def remove_service(self, zeroconf, service_type, name):
            with self.lock:
                self.names.discard(name)

    devices = []
    listener = Listener()
    with Zeroconf(ip_version=IPVersion.V4Only) as zeroconf:
        browser = ServiceBrowser(zeroconf, SERVICE_TYPE, listener)
        try:
            Event().wait(wait)
            with listener.lock:
                names = sorted(listener.names)
            for name in names:
                info = zeroconf.get_service_info(SERVICE_TYPE, name, timeout=500)
                if not info or not info.port:
                    continue
                addresses = info.parsed_addresses(IPVersion.V4Only)
                if addresses:
                    display_name = (info.properties.get(b"name") or b"").decode(errors="replace")
                    version = (info.properties.get(b"version") or b"unknown").decode(errors="replace")
                    devices.append(Device(display_name or name.removesuffix("." + SERVICE_TYPE),
                                          addresses[0], info.port, version))
        finally:
            browser.cancel()
    return sorted(devices, key=lambda device: (device.name.casefold(), device.address, device.port))


def run_async(operation, callback, *, executor=None):
    """Run operation in a worker, then call callback(result, error) on GTK's main loop."""
    def worker():
        try:
            result = operation()
        except Exception as error:
            GLib.idle_add(deliver, None, error)
        else:
            GLib.idle_add(deliver, result, None)

    def deliver(result, error):
        callback(result, error)
        return GLib.SOURCE_REMOVE

    if executor is not None:
        return executor.submit(worker)
    Thread(target=worker, daemon=True).start()


def cast_icon(dark=False):
    """Return a cookie widget for an app's cast button."""
    asset = Path(__file__).with_name("assets") / "cookiezi.svg"
    if asset.is_file():
        color = b"#ffffff" if dark else b"#000000"
        try:
            svg = asset.read_bytes().replace(b"currentColor", color)
            loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
            loader.write(svg)
            loader.close()
        except (OSError, GLib.Error):
            pass
        else:
            return Gtk.Image.new_from_pixbuf(loader.get_pixbuf())
    theme = Gtk.IconTheme.get_default()
    for name in ("cookie-bitten-symbolic", "cookie-bitten", "cookie-symbolic", "cookie"):
        if theme and theme.has_icon(name):
            return Gtk.Image.new_from_icon_name(name, Gtk.IconSize.BUTTON)
    return Gtk.Label(label="🍪")


def pick_device(parent):
    """Show the shared device picker and return a Device, or None on cancel."""
    dialog = Gtk.Dialog(title="Cast to Cookiezi", transient_for=parent,
                        modal=True, destroy_with_parent=True)
    dialog.set_default_size(380, 240)
    dialog.add_button("_Cancel", Gtk.ResponseType.CANCEL)
    refresh = dialog.add_button("_Refresh", Gtk.ResponseType.APPLY)
    dialog.add_button("_Cast", Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.OK)
    content = dialog.get_content_area()
    content.set_border_width(12)
    content.set_spacing(8)
    status = Gtk.Label(xalign=0, wrap=True)
    content.pack_start(status, False, False, 0)
    store = Gtk.ListStore(str, str, object)
    view = Gtk.TreeView(model=store)
    for title, index in (("Device", 0), ("Address", 1)):
        view.append_column(Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=index))
    selection = view.get_selection()
    selection.connect("changed", lambda selected: dialog.set_response_sensitive(
        Gtk.ResponseType.OK, selected.count_selected_rows() > 0))
    view.connect("row-activated", lambda *_: dialog.response(Gtk.ResponseType.OK))
    scroll = Gtk.ScrolledWindow()
    scroll.add(view)
    content.pack_start(scroll, True, True, 0)
    destroyed = False

    def on_destroy(*_):
        nonlocal destroyed
        destroyed = True

    def search_done(devices, error):
        if destroyed:
            return
        refresh.set_sensitive(True)
        if error:
            status.set_text(str(error))
        elif devices:
            status.set_text("Choose a device.")
            for device in devices:
                store.append((device.name, f"{device.address}:{device.port}", device))
            view.set_cursor(Gtk.TreePath.new_first())
            if dialog.get_focus() is None or dialog.get_focus() == dialog.get_widget_for_response(Gtk.ResponseType.CANCEL):
                view.grab_focus()
        else:
            status.set_text("No Cookiezi devices found on the local network.")

    def search():
        store.clear()
        dialog.set_response_sensitive(Gtk.ResponseType.OK, False)
        refresh.set_sensitive(False)
        status.set_text("Looking for Cookiezi devices…")
        run_async(discover_devices, search_done)

    dialog.connect("destroy", on_destroy)
    dialog.show_all()
    try:
        while not destroyed:
            search()
            response = dialog.run()
            if response == Gtk.ResponseType.OK:
                model, row = selection.get_selected()
                return model[row][2] if row is not None else None
            if response != Gtk.ResponseType.APPLY:
                return None
    finally:
        if not destroyed:
            dialog.destroy()
