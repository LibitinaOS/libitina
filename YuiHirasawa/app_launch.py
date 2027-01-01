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

"""Launch desktop entries and report failures without blocking the shell."""

from pathlib import Path
import re
import shutil
import time

from gi.repository import Gio, GLib

from settings import load_config
from backend import ApplicationCatalog


STARTUP_SECONDS = 10
SOFTWARE_RENDERING_ENV = {
    "LIBGL_ALWAYS_SOFTWARE": "1",
    "GSK_RENDERER": "cairo",
    "QT_QUICK_BACKEND": "software",
}


def software_rendering_enabled(app) -> bool:
    return app.get_id() in load_config()["software_rendering_apps"]


def _launch_context(app, context):
    context = context if context is not None else Gio.AppLaunchContext()
    software = software_rendering_enabled(app)
    if software:
        for variable, value in SOFTWARE_RENDERING_ENV.items():
            context.setenv(variable, value)
    return context, software


def _desktop_entry(app):
    """Copy an entry for direct execution, preserving its original %k path."""
    entry = GLib.KeyFile()
    filename = app.get_filename()
    if filename:
        entry.load_from_file(filename, GLib.KeyFileFlags.NONE)
    else:
        entry.set_string("Desktop Entry", "Type", "Application")
        entry.set_string("Desktop Entry", "Name", app.get_display_name())
        entry.set_string("Desktop Entry", "Exec", app.get_commandline() or "")

    command = entry.get_string("Desktop Entry", "Exec")
    if filename:
        quoted_filename = '"' + re.sub(r'([\\"`$])', r'\\\1', filename.replace("%", "%%")) + '"'
        command = re.sub(r"%%|%k", lambda match: quoted_filename if match[0] == "%k" else "%%", command)
        entry.set_string("Desktop Entry", "Exec", command)
    return entry


def launch_in_foot(app, context=None) -> None:
    """Run the desktop entry's Exec command in a terminal that stays open."""
    context, _software = _launch_context(app, context)
    entry = _desktop_entry(app)
    command = entry.get_string("Desktop Entry", "Exec")
    if not command.strip():
        raise ValueError("This application has no command to retry in foot.")
    # GIO expands the original Exec field codes and preserves Path and Icon.
    # Disable activation/terminal wrapping so output goes to this foot window.
    entry.set_string("Desktop Entry", "Exec", f"foot --hold -- {command}")
    entry.set_boolean("Desktop Entry", "Terminal", False)
    entry.set_boolean("Desktop Entry", "DBusActivatable", False)
    keys, _ = entry.get_keys("Desktop Entry")
    if "TryExec" in keys:
        entry.remove_key("Desktop Entry", "TryExec")
    terminal_app = Gio.DesktopAppInfo.new_from_keyfile(entry)
    if terminal_app is None:
        raise ValueError("Could not prepare this application for launch in foot.")
    if not terminal_app.launch([], context):
        raise OSError("Could not start foot. Check that foot is installed.")


def launch_application(app, on_error, context=None) -> bool:
    """Report spawn/activation errors and abnormal exits during startup.

    GIO retains desktop-entry handling (Exec field codes, working directory,
    terminal commands). Entries with Exec run in the shell session environment;
    activation-only entries still use D-Bus. Only directly spawned children can
    be watched; applications that detach or use D-Bus own their process lifecycle.
    """
    name = app.get_display_name()
    started = time.monotonic()
    reported = False

    def report(detail):
        nonlocal reported
        if not reported:
            reported = True
            on_error(f"Could not launch {name}", detail)

    def exited(pid, status):
        # Keep the watch even after startup so every child is reaped.
        GLib.spawn_close_pid(pid)
        if time.monotonic() - started > STARTUP_SECONDS:
            return
        try:
            GLib.spawn_check_wait_status(status)
        except GLib.Error as exc:
            report(f"The program exited during startup.\n\n{exc.message}")

    def spawned(_app, pid, _data):
        GLib.child_watch_add(GLib.PRIORITY_DEFAULT, pid, exited)

    try:
        context, _software = _launch_context(app, context)
        launch_app = app
        if app.get_boolean("DBusActivatable") and (app.get_commandline() or "").strip():
            # D-Bus services may have a stale or incomplete display environment.
            # Use Exec just as the foot retry does, inheriting this session
            # and any per-app rendering overrides.
            entry = _desktop_entry(app)
            entry.set_boolean("Desktop Entry", "DBusActivatable", False)
            launch_app = Gio.DesktopAppInfo.new_from_keyfile(entry)
            if launch_app is None:
                raise ValueError("Could not prepare this application for direct launch.")
        context.connect(
            "launch-failed",
            lambda *_: report("The application could not be activated."),
        )
        success = launch_app.launch_uris_as_manager(
            [], context, GLib.SpawnFlags.SEARCH_PATH | GLib.SpawnFlags.DO_NOT_REAP_CHILD,
            None, None, spawned, None,
        )
    except (GLib.Error, OSError, ValueError) as exc:
        report(str(exc))
        return False
    if not success:
        report("The application did not start.")
    return bool(success) and not reported


def launch_settings(section, on_error) -> bool:
    """Open a section in the user install, falling back to a system install."""
    data_dirs = dict.fromkeys((GLib.get_user_data_dir(), *GLib.get_system_data_dirs(), '/usr/share'))
    paths = iter(Path(data_dir) / 'libitina/applications/YuiSettings/launch.sh' for data_dir in data_dirs)
    last_error = 'Yui Settings is not installed.'

    def start():
        nonlocal last_error
        for path in paths:
            if not path.is_file():
                continue
            launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.NONE)
            launcher.set_cwd(str(path.parent))
            try:
                process = launcher.spawnv([str(path), '--section', section])
            except GLib.Error as exc:
                last_error = exc.message
                continue
            process.wait_check_async(None, finished, time.monotonic())
            return True
        on_error(last_error)
        return False

    def finished(process, result, started):
        nonlocal last_error
        try:
            process.wait_check_finish(result)
        except GLib.Error as exc:
            if time.monotonic() - started <= STARTUP_SECONDS:
                last_error = exc.message
                start()

    return start()


def application_details(app) -> str:
    """Return copyable launch metadata and the original desktop file."""
    icon = app.get_icon()
    software = software_rendering_enabled(app)
    values = (
        ("Name", app.get_display_name()),
        ("Desktop ID", app.get_id()),
        ("Desktop file", app.get_filename()),
        ("Description", app.get_description()),
        ("Executable", app.get_executable()),
        ("Command", app.get_commandline()),
        ("Working directory", app.get_string("Path")),
        ("Icon", icon.to_string() if icon else None),
        ("Startup WM class", app.get_startup_wm_class()),
        ("Categories", app.get_categories()),
        ("MIME types", ", ".join(app.get_supported_types() or [])),
        ("Terminal", app.get_boolean("Terminal")),
        ("D-Bus activation", app.get_boolean("DBusActivatable")),
        ("Software rendering", software),
    )
    details = "\n".join(
        f"{label}: {value if value is not None and value != '' else '(not set)'}"
        for label, value in values
    )
    if software:
        details += "\nLaunch environment:\n" + "\n".join(
            f"  {key}={value}" for key, value in SOFTWARE_RENDERING_ENV.items()
        )
    if app.get_boolean("DBusActivatable") and (app.get_commandline() or "").strip():
        details += "\nYui launches Exec directly using the shell session environment."
    filename = app.get_filename()
    if filename:
        try:
            contents = Path(filename).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            contents = f"Could not read desktop file: {exc}"
        details += "\n\nDesktop file contents:\n\n" + contents
    return details



def is_pkg_app(app) -> bool:
    return app.get_boolean("X-LibitinaOS-InstalledFromPkg")


def can_uninstall(app) -> bool:
    filename = app.get_filename()
    if not filename or not (is_pkg_app(app) or app.get_boolean("X-LibitinaOS-ForumPWA")):
        return False
    path = Path(filename)
    applications = Path(GLib.get_user_data_dir()) / "applications"
    return path.parent == applications and not path.is_symlink()


def pkg_data_directory(app) -> Path:
    path = Path(app.get_string("X-LibitinaOS-PkgDataDir") or "")
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("The package data directory must be an absolute directory path.")
    directory = path.resolve()
    data = Path(GLib.get_user_data_dir()).resolve()
    home = Path.home().resolve()
    protected = (home, home / ".local", data, data / "applications", data / "icons",
                 Path(GLib.get_user_cache_dir()).resolve(), Path(GLib.get_user_config_dir()).resolve())
    if not any(directory.is_relative_to(root) for root in (home, data)) or any(
            root.is_relative_to(directory) or directory.is_relative_to(root)
            for root in (data / "applications", data / "icons")) or any(
            root.is_relative_to(directory) for root in protected):
        raise ValueError("The package data directory must point to a dedicated user app directory.")
    return directory


def uninstall_application(app, confirmed_directory: Path | None = None) -> None:
    filename = app.get_filename()
    current = Gio.DesktopAppInfo.new_from_filename(filename) if filename else None
    if current is None or not can_uninstall(current):
        raise ValueError("The application launcher is no longer available.")
    directory = pkg_data_directory(current) if is_pkg_app(current) else None
    if directory != confirmed_directory:
        raise ValueError("The package data directory changed. Reopen the uninstall dialog.")
    if directory is not None:
        try:
            shutil.rmtree(directory)
        except FileNotFoundError:
            if directory.exists():
                raise

    desktop_file = Path(filename)
    icon = Path(current.get_string("Icon") or "")
    icon_directory = Path(GLib.get_user_data_dir()) / "icons/hicolor/256x256/apps"
    user_icons = icon_directory.parents[2]
    managed_icon = icon.parent == icon_directory and icon.suffix == ".png"
    if directory is not None and icon.is_absolute():
        managed_icon = icon.parent.resolve().is_relative_to(user_icons.resolve()) and (
            icon.is_file() or icon.is_symlink())
    if managed_icon:
        for other in ApplicationCatalog._desktop_files():
            if other == desktop_file:
                continue
            entry = GLib.KeyFile()
            try:
                entry.load_from_file(str(other), GLib.KeyFileFlags.NONE)
            except GLib.Error:
                continue
            for group in entry.get_groups()[0]:
                try:
                    reference = entry.get_string(group, "Icon")
                except GLib.Error:
                    continue
                path = Path(reference).expanduser()
                if reference in (icon.stem, icon.name) or (
                        path.is_absolute() and path.resolve() == icon.resolve()):
                    desktop_file.unlink()
                    return
        icon.unlink(missing_ok=True)
    desktop_file.unlink()
