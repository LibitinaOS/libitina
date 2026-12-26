#!/usr/bin/env python3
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

"""Run Labwc with temporary Yui keybindings; preserve user settings."""

import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

from settings import DEFAULT_CONFIG, load_config


def merged_config(config_dirs, bindings):
    """Copy the session settings in Labwc's merge order."""
    root = ET.Element("labwc_config")
    # Match the desktop session's order: system files, Yui, then user settings.
    for directory in reversed(config_dirs[1:]):
        path = directory / "labwc" / "rc.xml"
        if path.is_file():
            root.extend(ET.parse(path).getroot())
    root.extend(ET.fromstring(bindings))
    user_path = config_dirs[0] / "labwc" / "rc.xml"
    if user_path.is_file():
        root.extend(ET.parse(user_path).getroot())
    return root


def mobile_xml(config_dirs, bindings):
    root = merged_config(config_dirs, bindings)
    rules = ET.SubElement(root, "windowRules")
    ET.SubElement(rules, "windowRule", identifier="*", serverDecoration="no")
    rule = ET.SubElement(rules, "windowRule", type="normal")
    ET.SubElement(rule, "action", name="Maximize")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def desktop_xml(config_dirs, bindings, needed_workspaces):
    root = merged_config(config_dirs, bindings)
    minimum = needed_workspaces
    for node in root:
        if node.tag.split("}")[-1].lower() == "desktops":
            try:
                configured = int(node.get("number", ""))
            except ValueError:
                continue
            minimum = max(needed_workspaces, configured)
    ET.SubElement(root, "desktops", number=str(minimum))
    keyboard = ET.SubElement(root, "keyboard")
    for number in range(1, needed_workspaces + 1):
        binding = ET.SubElement(keyboard, "keybind", key=f"W-{number}")
        ET.SubElement(binding, "action", name="GoToDesktop", to=str(number))
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def inclusive_sans_installed():
    try:
        families = subprocess.check_output(
            ["fc-list", "--format", "%{family}\n", "Inclusive Sans"],
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    return any("Inclusive Sans" in line.split(",") for line in families.splitlines())


def overlay_xml(config_dirs):
    root = ET.Element("labwc_config")
    if inclusive_sans_installed():
        theme = ET.SubElement(root, "theme")
        for place in ("ActiveWindow", "InactiveWindow", "MenuHeader", "MenuItem", "OnScreenDisplay"):
            font = ET.SubElement(theme, "font", place=place)
            ET.SubElement(font, "name").text = "Inclusive Sans"
    keyboard = ET.SubElement(root, "keyboard")
    has_bindings = False
    for directory in config_dirs:
        path = directory / "labwc" / "rc.xml"
        if path.is_file():
            config = ET.parse(path).getroot()
            has_bindings |= any(node.tag.split("}")[-1] == "keybind" for node in config.iter())
    if not has_bindings:
        ET.SubElement(keyboard, "default")
    command = shlex.join([sys.executable, str(Path(__file__).resolve().with_name("main.py")),
                          "--show-launcher"])
    for key in ("Super_L", "Super_R"):
        binding = ET.SubElement(keyboard, "keybind", key=key, onRelease="yes")
        ET.SubElement(binding, "action", name="Execute", command=command)
    binding = ET.SubElement(keyboard, "keybind", key="W-c")
    command = shlex.join([sys.executable, str(Path(__file__).resolve().with_name("main.py")),
                          "--control-center"])
    ET.SubElement(binding, "action", name="Execute", command=command)
    binding = ET.SubElement(keyboard, "keybind", key="W-l")
    command = shlex.join([sys.executable, str(Path(__file__).resolve().with_name("locker.py"))])
    ET.SubElement(binding, "action", name="Execute", command=command)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def main():
    environment = os.environ.copy()
    # A login compositor must acquire the seat, rather than accidentally nesting
    # inside LightDM's X11 greeter via an inherited DISPLAY.

    if "--nested" in sys.argv:
        if environment.get("WAYLAND_DISPLAY"):
            environment["WLR_BACKENDS"] = "wayland"
            environment["WLR_WL_OUTPUTS"] = "1"
        elif environment.get("DISPLAY"):
            environment["WLR_BACKENDS"] = "x11"
        else:
            pass
    else:
        environment.pop("DISPLAY", None)
        environment.pop("WAYLAND_DISPLAY", None)
    environment['XDG_SESSION_TYPE'] = 'wayland'
    environment['XDG_CURRENT_DESKTOP'] = 'labwc'
    environment['GDK_BACKEND'] = 'wayland'
    system_dirs = environment.get("XDG_CONFIG_DIRS") or "/etc/xdg"
    user_dir = Path(environment.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    config_dirs = [user_dir, *(Path(p) for p in system_dirs.split(":") if p)]
    try:
        config = load_config()
        shell = config["shell"]
        xml = overlay_xml(config_dirs)
        with tempfile.TemporaryDirectory(prefix="yui-labwc-") as temporary:
            directory = Path(temporary) / "labwc"
            directory.mkdir()
            (directory / "rc.xml").write_bytes(xml)
            # Keep Labwc's search paths for theme and startup files.
            environment["XDG_CONFIG_DIRS"] = temporary + ":" + system_dirs
            startup = shlex.join([sys.executable, str(Path(__file__).resolve().with_name("launcher.py"))])
            command = ["labwc", "--merge-config", "--startup", startup]
            if shell == "desktop":
                desktop_path = Path(temporary) / "desktop-rc.xml"
                needed = config.get("needed_workspaces", DEFAULT_CONFIG["needed_workspaces"])
                desktop_path.write_bytes(desktop_xml(config_dirs, xml, needed))
                command.extend(["--config", str(desktop_path)])
            elif shell == "mobile":
                mobile_path = Path(temporary) / "mobile-rc.xml"
                mobile_path.write_bytes(mobile_xml(config_dirs, xml))
                command.extend(["--config", str(mobile_path)])
            if not environment.get('DBUS_SESSION_BUS_ADDRESS'):
                command = ['dbus-run-session', '--', *command]
            return subprocess.run(command,
                                  env=environment).returncode
    except (OSError, ET.ParseError) as exc:
        print(f"Could not start YuiHirasawa: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
