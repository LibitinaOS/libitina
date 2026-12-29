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

"""Shared compositor, application discovery, and session services for both shells."""

import os
import re
import select
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import traceback
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from queue import SimpleQueue
from typing import Any, Callable

from gi.repository import Gio, GLib

from startup_warning import show_startup_warning

# Wire-compatible subset of wlr-protocols/unstable/
# wlr-foreign-toplevel-management-unstable-v1.xml. Both labwc 0.8.3
# (Debian 13) and 0.20.2 (Debian 14 testing) implement this interface.
# Keep every request/event in opcode order, including unused requests.
WLR_PROTOCOL_XML = """
<protocol name="wlr_foreign_toplevel_management_unstable_v1">
  <interface name="zwlr_foreign_toplevel_manager_v1" version="3">
    <request name="stop"/>
    <event name="toplevel">
      <arg name="toplevel" type="new_id" interface="zwlr_foreign_toplevel_handle_v1"/>
    </event>
    <event name="finished"/>
  </interface>
  <interface name="zwlr_foreign_toplevel_handle_v1" version="3">
    <enum name="state">
      <entry name="maximized" value="0"/>
      <entry name="minimized" value="1"/>
      <entry name="activated" value="2"/>
      <entry name="fullscreen" value="3" since="2"/>
    </enum>
    <request name="set_maximized"/>
    <request name="unset_maximized"/>
    <request name="set_minimized"/>
    <request name="unset_minimized"/>
    <request name="activate">
      <arg name="seat" type="object" interface="wl_seat"/>
    </request>
    <request name="close"/>
    <request name="set_rectangle">
      <arg name="surface" type="object" interface="wl_surface"/>
      <arg name="x" type="int"/>
      <arg name="y" type="int"/>
      <arg name="width" type="int"/>
      <arg name="height" type="int"/>
    </request>
    <request name="destroy" type="destructor"/>
    <request name="set_fullscreen" since="2">
      <arg name="output" type="object" interface="wl_output" allow-null="true"/>
    </request>
    <request name="unset_fullscreen" since="2"/>
    <event name="title">
      <arg name="title" type="string"/>
    </event>
    <event name="app_id">
      <arg name="app_id" type="string"/>
    </event>
    <event name="output_enter">
      <arg name="output" type="object" interface="wl_output"/>
    </event>
    <event name="output_leave">
      <arg name="output" type="object" interface="wl_output"/>
    </event>
    <event name="state">
      <arg name="state" type="array"/>
    </event>
    <event name="done"/>
    <event name="closed"/>
    <event name="parent" since="3">
      <arg name="parent" type="object" interface="zwlr_foreign_toplevel_handle_v1" allow-null="true"/>
    </event>
  </interface>
</protocol>
"""

# Wire-compatible subset of wayland-protocols/staging/ext-workspace.
# Older PyWayland packages need bindings generated at runtime.
# The unused assign request keeps its object argument but omits its type
# metadata to avoid a circular import between the generated handle classes.
WORKSPACE_PROTOCOL_XML = """
<protocol name="ext_workspace_v1">
  <interface name="ext_workspace_manager_v1" version="1">
    <request name="commit"/>
    <request name="stop"/>
    <event name="workspace_group">
      <arg name="group" type="new_id" interface="ext_workspace_group_handle_v1"/>
    </event>
    <event name="workspace">
      <arg name="workspace" type="new_id" interface="ext_workspace_handle_v1"/>
    </event>
    <event name="done"/>
    <event name="finished" type="destructor"/>
  </interface>
  <interface name="ext_workspace_group_handle_v1" version="1">
    <request name="create_workspace"><arg name="name" type="string"/></request>
    <request name="destroy" type="destructor"/>
    <event name="capabilities"><arg name="capabilities" type="uint"/></event>
    <event name="output_enter"><arg name="output" type="object" interface="wl_output"/></event>
    <event name="output_leave"><arg name="output" type="object" interface="wl_output"/></event>
    <event name="workspace_enter">
      <arg name="workspace" type="object" interface="ext_workspace_handle_v1"/>
    </event>
    <event name="workspace_leave">
      <arg name="workspace" type="object" interface="ext_workspace_handle_v1"/>
    </event>
    <event name="removed"/>
  </interface>
  <interface name="ext_workspace_handle_v1" version="1">
    <request name="destroy" type="destructor"/>
    <request name="activate"/>
    <request name="deactivate"/>
    <request name="assign">
      <arg name="group" type="object"/>
    </request>
    <request name="remove"/>
    <event name="id"><arg name="id" type="string"/></event>
    <event name="name"><arg name="name" type="string"/></event>
    <event name="coordinates"><arg name="coordinates" type="array"/></event>
    <event name="state"><arg name="state" type="uint"/></event>
    <event name="capabilities"><arg name="capabilities" type="uint"/></event>
    <event name="removed"/>
  </interface>
</protocol>
"""


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value or "")


@dataclass
class WindowInfo:
    key: str
    title: str
    app_id: str = ""
    window_id: str = ""
    active: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def group_key(self) -> str:
        return self.app_id or self.key


class WaylandWindowCollector:
    """Direct Wayland client for foreign toplevels and optional workspace switching."""

    def __init__(self, *, workspaces=False):
        self._windows: list[WindowInfo] = []
        self._handles: dict[str, Any] = {}
        self._globals: dict[str, tuple[int, int]] = {}
        self._seat = None
        self._manager = None
        self._manager_finished = False
        self._commands: SimpleQueue[tuple[str, str]] = SimpleQueue()
        self._collect_workspaces = workspaces
        self._workspaces: tuple[Any, ...] = ()
        self._workspace_commands: SimpleQueue[Any] = SimpleQueue()
        self._wake_reader, self._wake_writer = socket.socketpair()
        self._wake_writer.setblocking(False)
        self._thread = threading.Thread(target=self._run, name="TaskbarWaylandWindows", daemon=True)
        self._thread.start()

    def windows(self) -> list[WindowInfo]:
        return list(self._windows)

    def manage_window(self, window_id: str, action: str) -> bool:
        if not window_id or window_id not in self._handles:
            return False
        if action == "activate" and self._seat is None:
            return False
        self._commands.put((window_id, action))
        self._wake_collector()
        return True

    def workspace_available(self, number: int) -> bool:
        workspaces = self._workspaces
        return 1 <= number <= len(workspaces) and workspaces[number - 1] is not None

    def switch_workspace(self, number: int) -> None:
        workspaces = self._workspaces
        if 1 <= number <= len(workspaces):
            handle = workspaces[number - 1]
            if handle is not None:
                self._workspace_commands.put(handle)
            self._wake_collector()

    def _wake_collector(self) -> None:
        try:
            self._wake_writer.send(b"\0")
        except BlockingIOError:
            # A full socket already has a pending wakeup.
            pass

    def _run(self) -> None:
        try:
            from pywayland.client import Display
            from pywayland.protocol.wayland import WlSeat
        except Exception as exc:
            # PyWayland replaces all native-module import failures with a
            # generic ffi_build.py suggestion. Preserve the original exception
            # (e.g. a missing shared library) instead of hiding it in that hint.
            print(f"taskbar: pywayland unavailable using {sys.executable}", file=sys.stderr)
            traceback.print_exception(type(exc), exc, exc.__traceback__)
            cause = exc.__cause__ or exc.__context__ or exc
            # GTK dialogs must be created on the main thread.
            GLib.idle_add(
                show_startup_warning, "PyWayland issue",
                f"Could not load PyWayland. Yui will run without the list of open windows. You may need to install PyWayland. If using a built LibitinaOS image this should not happen. If so, please file an issue.",
            )
            return

        while True:
            self._globals.clear()
            self._seat = None
            self._manager = None
            self._manager_finished = False
            display = None
            try:
                display = Display()
                display.connect()
                self._collect(display, WlSeat)
            except Exception as exc:
                print(f"taskbar: Wayland collector failed: {exc}", file=sys.stderr)
            finally:
                self._handles.clear()
                self._windows = []
                self._workspaces = ()
                if display is not None:
                    try:
                        display.disconnect()
                    except Exception as exc:
                        print(f"taskbar: Wayland disconnect failed: {exc}", file=sys.stderr)
            time.sleep(5)

    def _collect(self, display, seat_interface) -> None:
        registry = display.get_registry()
        registry.dispatcher["global"] = self._on_global
        registry.dispatcher["global_remove"] = self._on_global_remove
        self._roundtrip(display)

        has_toplevels = self._bind_wlr(registry)
        workspace_manager = self._bind_workspaces(registry) if self._collect_workspaces else None
        if not has_toplevels and workspace_manager is None:
            return

        # The seat is only needed to activate a window. A failed seat bind
        # must not prevent the toplevel manager from listing windows.
        seat = self._globals.get("wl_seat")
        if seat:
            try:
                name, version = seat
                self._seat = registry.bind(name, seat_interface, min(version, seat_interface.version))
            except Exception as exc:
                print(f"taskbar: unable to bind Wayland seat: {exc}", file=sys.stderr)

        self._roundtrip(display)
        wayland_fd = display.get_fd()
        wake_fd = self._wake_reader.fileno()
        while not self._manager_finished:
            self._drain_commands()
            while not self._workspace_commands.empty():
                handle = self._workspace_commands.get()
                if handle in self._workspaces:
                    handle.activate()
                    workspace_manager.commit()
            display.dispatch(block=False)
            if self._manager_finished:
                break
            writable = [wayland_fd] if display.flush() < 0 else []
            readable, _, _ = select.select([wayland_fd, wake_fd], writable, [])
            if wake_fd in readable:
                self._wake_reader.recv(4096)
            if wayland_fd in readable:
                display.dispatch(block=True)

    @staticmethod
    def _roundtrip(display) -> None:
        # PyWayland 0.4.18 returns -1 here rather than raising on disconnect.
        if display.roundtrip() == -1:
            raise RuntimeError("Wayland roundtrip failed; compositor disconnected")

    def _on_global(self, _registry, name: int, interface: str, version: int) -> None:
        self._globals[_text(interface)] = (int(name), int(version))

    def _on_global_remove(self, _registry, name: int) -> None:
        for interface, (global_name, _version) in list(self._globals.items()):
            if global_name == int(name):
                self._globals.pop(interface, None)

    def _bind_wlr(self, registry) -> bool:
        item = self._globals.get("zwlr_foreign_toplevel_manager_v1")
        if item is None:
            print("taskbar: compositor does not expose zwlr_foreign_toplevel_manager_v1", file=sys.stderr)
            return False
        cls = self._import_protocol_class() or self._generate_wlr_protocol_class()
        if cls is None:
            print("taskbar: unable to load foreign-toplevel protocol", file=sys.stderr)
            return False
        name, version = item
        manager = registry.bind(name, cls, min(version, cls.version, 3))
        manager.dispatcher["toplevel"] = self._on_toplevel
        manager.dispatcher["finished"] = self._on_finished
        self._manager = manager
        return True

    def _on_finished(self, manager) -> None:
        self._manager_finished = True
        self._handles.clear()
        self._windows = []
        # finished destroys the server object; only release the local proxy.
        manager.destroy()
        self._manager = None

    def _bind_workspaces(self, registry):
        name_and_version = self._globals.get("ext_workspace_manager_v1")
        if name_and_version is None:
            return None
        try:
            from pywayland.protocol.ext_workspace_v1 import ExtWorkspaceManagerV1
        except ImportError:
            ExtWorkspaceManagerV1 = self._generate_protocol_class(
                WORKSPACE_PROTOCOL_XML, "ext_workspace_v1", "ExtWorkspaceManagerV1",
                ("ext_workspace_manager_v1", "ext_workspace_group_handle_v1",
                 "ext_workspace_handle_v1"),
            )
        if ExtWorkspaceManagerV1 is None:
            return None

        name, _version = name_and_version
        manager = registry.bind(name, ExtWorkspaceManagerV1, 1)
        handles = {}
        groups = set()

        def add_workspace(_manager, handle):
            handles[handle] = False
            handle.dispatcher["capabilities"] = lambda h, caps: handles.update({h: bool(caps & 1)})
            handle.dispatcher["removed"] = remove_workspace

        def remove_workspace(handle):
            del handles[handle]
            handle.destroy()

        def add_group(_manager, group):
            groups.add(group)
            group.dispatcher["removed"] = remove_group

        def remove_group(group):
            groups.remove(group)
            group.destroy()

        def publish(_manager):
            # Labwc announces its single group's workspaces in desktop order.
            self._workspaces = tuple(handle if can_activate else None
                                     for handle, can_activate in handles.items())

        def finished(manager):
            self._workspaces = ()
            manager.destroy()

        manager.dispatcher["workspace_group"] = add_group
        manager.dispatcher["workspace"] = add_workspace
        manager.dispatcher["done"] = publish
        manager.dispatcher["finished"] = finished
        return manager

    def _import_protocol_class(self):
        for module_name in (
            "pywayland.protocol.wlr_foreign_toplevel_management_unstable_v1",
            "pywayland.protocol.wlr_foreign_toplevel_management_unstable_v1.zwlr_foreign_toplevel_manager_v1",
            "taskbar_wayland_protocols.wlr_foreign_toplevel_management_unstable_v1",
        ):
            try:
                value = getattr(import_module(module_name), "ZwlrForeignToplevelManagerV1", None)
                if value is not None:
                    return value
            except Exception:
                pass
        return None

    def _generate_wlr_protocol_class(self):
        return self._generate_protocol_class(
            WLR_PROTOCOL_XML, "wlr_foreign_toplevel_management_unstable_v1",
            "ZwlrForeignToplevelManagerV1",
            ("zwlr_foreign_toplevel_manager_v1", "zwlr_foreign_toplevel_handle_v1"),
        )

    @staticmethod
    def _generate_protocol_class(xml, module_name, class_name, interfaces):
        try:
            from pywayland.scanner.protocol import Protocol
        except Exception:
            return None
        package_name = f"taskbar_{module_name}"
        # A failed import can leave the package cached after its temporary
        # directory has gone away. Clear it before each generation attempt.
        for name in list(sys.modules):
            if name == package_name or name.startswith(f"{package_name}."):
                del sys.modules[name]
        try:
            with tempfile.TemporaryDirectory(prefix="taskbar_pywayland_") as directory:
                root = Path(directory)
                package = root / package_name
                xml_path = root / f"{module_name}.xml"
                package.mkdir()
                (package / "__init__.py").write_text("", encoding="utf-8")
                wayland = package / "wayland"
                wayland.mkdir()
                (wayland / "__init__.py").write_text(
                    "from pywayland.protocol.wayland import WlOutput, WlSeat, WlSurface\n"
                    "WlOutputProxy = WlOutput.proxy_class\n"
                    "WlSeatProxy = WlSeat.proxy_class\n"
                    "WlSurfaceProxy = WlSurface.proxy_class\n",
                    encoding="utf-8",
                )
                xml_path.write_text(textwrap.dedent(xml).strip(), encoding="utf-8")
                Protocol.parse_file(str(xml_path)).output(str(package), {
                    **dict.fromkeys(interfaces, module_name),
                    "wl_output": "wayland", "wl_seat": "wayland", "wl_surface": "wayland",
                })
                sys.path.insert(0, str(root))
                try:
                    module = import_module(f"{package_name}.{module_name}")
                    return getattr(module, class_name, None)
                finally:
                    sys.path.remove(str(root))
        except Exception as exc:
            for name in list(sys.modules):
                if name == package_name or name.startswith(f"{package_name}."):
                    del sys.modules[name]
            print(f"taskbar: failed to generate {module_name} protocol: {exc}", file=sys.stderr)
            return None

    def _on_toplevel(self, _manager, handle) -> None:
        data = {"window_id": str(id(handle)), "title": "Window", "app_id": "", "active": False}

        def update(**values):
            data.update(values)

        handle.dispatcher["title"] = lambda _h, title: update(title=_text(title) or "Window")
        handle.dispatcher["app_id"] = lambda _h, app_id: update(app_id=_text(app_id))
        handle.dispatcher["state"] = lambda _h, state: update(active=self._is_active(state))
        handle.dispatcher["closed"] = lambda _h: self._remove(data["window_id"])
        handle.dispatcher["done"] = lambda _h: self._upsert(data)
        self._handles[data["window_id"]] = handle

    @staticmethod
    def _is_active(state) -> bool:
        if isinstance(state, (list, tuple)):
            return 2 in state
        # wl_array contains native-endian uint32 enums, not individual bytes.
        try:
            return any(value == 2 for (value,) in struct.iter_unpack("=I", bytes(state)))
        except (TypeError, ValueError, struct.error):
            return False

    def _upsert(self, data: dict[str, Any]) -> None:
        window = WindowInfo(
            key=data["window_id"], title=str(data.get("title") or "Window"),
            app_id=str(data.get("app_id") or ""), window_id=data["window_id"],
            active=bool(data.get("active")), raw=dict(data),
        )
        self._windows = [w for w in self._windows if w.key != window.key] + [window]

    def _remove(self, key: str) -> None:
        handle = self._handles.pop(key, None)
        self._windows = [w for w in self._windows if w.key != key]
        if handle is not None:
            handle.destroy()

    def _drain_commands(self) -> None:
        while not self._commands.empty():
            window_id, action = self._commands.get()
            handle = self._handles.get(window_id)
            if handle is None:
                continue
            try:
                if action == "activate" and self._seat is not None:
                    handle.activate(self._seat)
                elif action == "minimize": handle.set_minimized()
                elif action == "restore": handle.unset_minimized()
                elif action == "maximize": handle.set_maximized()
                elif action == "unmaximize": handle.unset_maximized()
                elif action == "close": handle.close()
            except Exception as exc:
                print(f"taskbar: {action} failed: {exc}", file=sys.stderr)


class ApplicationCatalog:
    """Desktop application metadata shared by launchers and window lists."""

    def _watch_applications(self, callback):
        monitor = Gio.AppInfoMonitor.get()
        handler = monitor.connect("changed", lambda *_: callback())
        self.connect("destroy", lambda *_: monitor.disconnect(handler))

    def _desktop_icon_spec(self, app_id: str, title: str) -> tuple[str, str]:
        key = (app_id, title)
        if key in self._desktop_icon_cache:
            return self._desktop_icon_cache[key]
        identity = str(app_id or "").removesuffix(".desktop").casefold()
        normalized_id, normalized_title = self._normalize(app_id), self._normalize(title)
        fallback = ("theme", app_id) if app_id else ("", "")
        best_score, result = 0, fallback
        for desktop_file in self._desktop_files():
            try:
                kf = GLib.KeyFile()
                kf.load_from_file(str(desktop_file), GLib.KeyFileFlags.NONE)
            except GLib.Error:
                continue

            def field(name):
                try:
                    return kf.get_string("Desktop Entry", name)
                except GLib.Error:
                    return ""

            desktop_id = desktop_file.stem.casefold()
            wmclass, name, command = field("StartupWMClass"), field("Name"), field("Exec")
            try:
                arguments = shlex.split(command)
            except ValueError:
                arguments = []
            executable = Path(arguments[0]).name if arguments else ""
            android = (desktop_id.startswith("waydroid.") or executable == "waydroid"
                       or "X-WayDroid-App;" in field("Categories"))
            ids = {desktop_id}
            if desktop_id.startswith("waydroid."):
                ids.add(desktop_id[len("waydroid."):])
            score = 0
            if identity and identity in ids:
                score = 100
            elif identity and identity == wmclass.casefold():
                score = 90
            elif normalized_id and normalized_id == self._normalize(executable):
                score = 80
            elif normalized_id and normalized_id in {self._normalize(value) for value in (*ids, wmclass)}:
                score = 70
            elif not android and normalized_id and normalized_id == self._normalize(name):
                score = 40
            elif not android and normalized_title and normalized_title == self._normalize(name):
                score = 10
            # Titles such as Settings and Camera are shared by unrelated apps.
            # In particular, a Waydroid launcher requires an identity match.
            if score <= best_score:
                continue
            icon = field("Icon").strip()
            best_score = score
            # Missing metadata must not make a strong match fall through to
            # an unrelated application that happens to have the same title.
            result = (("path", os.path.expanduser(icon)) if icon.startswith(("/", "~"))
                      else ("theme", icon)) if icon else fallback
        self._desktop_icon_cache[key] = result
        return result

    @staticmethod
    def _normalize(value: Any) -> str:
        value = Path(str(value or "").strip().lower()).name
        if value.endswith(".desktop"):
            value = value[:-8]
        return re.sub(r"[^a-z0-9_-]+", "", value)

    @staticmethod
    def _desktop_files() -> list[Path]:
        roots = dict.fromkeys((GLib.get_user_data_dir(), *GLib.get_system_data_dirs()))
        result = []
        for root in roots:
            try: result.extend((Path(root) / "applications").rglob("*.desktop"))
            except Exception: pass
        return result

    @staticmethod
    def _applications() -> list[Gio.DesktopAppInfo]:
        # GIO resolves XDG precedence and canonical IDs (including subfolders),
        # so Details and per-application settings refer to the installed ID.
        apps = [app for app in Gio.AppInfo.get_all()
                if isinstance(app, Gio.DesktopAppInfo) and app.should_show()]
        return sorted(apps, key=lambda app: app.get_display_name().casefold())


def open_audio_settings() -> None:
    subprocess.Popen(
        ["pavucontrol"], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    )


def run_session_action(command: tuple[str, ...]) -> None:
    Gio.Subprocess.new(command, Gio.SubprocessFlags.NONE)


class KeyboardVisibilityMonitor:
    """Report Squeekboard visibility without depending on shell widgets."""

    OSK_BUS_NAME = "sm.puri.OSK0"
    OSK_OBJECT_PATH = "/sm/puri/OSK0"
    OSK_INTERFACE = "sm.puri.OSK0"

    def __init__(self, on_visibility_changed: Callable[[bool], None]):
        self._osk_proxy = None
        self._on_visibility_changed = on_visibility_changed
        self._watch_osk_visibility()

    def _watch_osk_visibility(self) -> None:
        Gio.DBusProxy.new_for_bus(
            Gio.BusType.SESSION,
            Gio.DBusProxyFlags.DO_NOT_AUTO_START,
            None,
            self.OSK_BUS_NAME,
            self.OSK_OBJECT_PATH,
            self.OSK_INTERFACE,
            None,
            self._on_osk_proxy_ready,
        )

    def _on_osk_proxy_ready(self, _source, result) -> None:
        try:
            self._osk_proxy = Gio.DBusProxy.new_for_bus_finish(result)
        except GLib.Error as exc:
            print(f"taskbar: unable to monitor Squeekboard: {exc}", file=sys.stderr)
            return
        self._osk_proxy.connect("g-properties-changed", self._on_osk_properties_changed)
        self._osk_proxy.connect("notify::g-name-owner", self._on_osk_name_owner_changed)
        self._sync_osk_visibility()

    def _on_osk_properties_changed(self, _proxy, changed, _invalidated) -> None:
        values = changed.unpack()
        if "Visible" in values:
            self._on_visibility_changed(bool(values["Visible"]))

    def _on_osk_name_owner_changed(self, _proxy, _property) -> None:
        self._sync_osk_visibility()

    def _sync_osk_visibility(self) -> None:
        if self._osk_proxy is None or self._osk_proxy.get_name_owner() is None:
            self._on_visibility_changed(False)
            return
        visible = self._osk_proxy.get_cached_property("Visible")
        self._on_visibility_changed(bool(visible.unpack()) if visible is not None else False)
