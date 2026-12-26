#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Interactive Debian 13 dependency installer for LibitinaOS components."""

import argparse
from dataclasses import dataclass
import os
import shlex
import shutil
import subprocess
import sys


PYTHON = ("python3",)
GTK = PYTHON + ("python3-gi", "gir1.2-gtk-3.0")
HANDY = GTK + ("gir1.2-handy-1",)
LAYER_SHELL = GTK + ("gir1.2-gtklayershell-0.1",)
GSTREAMER = ("gir1.2-gstreamer-1.0", "gstreamer1.0-plugins-base")
QT_WEBENGINE = PYTHON + (
    "python3-pyside6.qtcore", "python3-pyside6.qtgui", "python3-pyside6.qtwidgets",
    "python3-pyside6.qtwebenginecore", "python3-pyside6.qtwebenginewidgets",
)


@dataclass(frozen=True)
class Component:
    name: str
    launch: tuple[str, ...]
    extras: tuple[str, ...] = ()


CATALOG = {
    "System components": (
        Component("BuildTool", PYTHON, (
            "debootstrap", "git", "coreutils", "mount", "util-linux", "fdisk", "parted",
            "udev", "e2fsprogs", "dosfstools", "qemu-utils", "qemu-user",
            "qemu-user-binfmt", "tar", "gzip", "squashfs-tools",
        )),
        Component("Control / HDMI-CEC", PYTHON, ("v4l-utils", "python3-evdev", "udev")),
        Component("Cookiezi receiver", PYTHON + ("python3-flask", "python3-zeroconf"), ("mpv",)),
        Component("DeNura", PYTHON),
        Component("DrNaomi", GTK + ("python3-systemd",), ("systemd-coredump",)),
        Component("EbenEvergarden", GTK, ("libpam-systemd",)),
        Component("Integration / ConverganceClient", GTK + ("gir1.2-gtk-vnc-2.0",)),
        Component("MeVeSo / ModemSim", PYTHON),
        Component("OpenWidgets desktop", QT_WEBENGINE + ("python3-flask",), (
            "python3-requests", "ca-certificates", "qt6-wayland", "libxcb-cursor0",
            "fonts-dejavu-core",
        )),
        Component("OpenWidgets server", PYTHON + ("python3-flask",), (
            "python3-requests", "ca-certificates",
        )),
        Component("Setup / First boot", GTK, (
            "gir1.2-gtklayershell-0.1", "labwc", "lightdm", "lightdm-gtk-greeter",
            "xserver-xorg", "network-manager", "locales", "keyboard-configuration", "sudo",
            "passwd", "ca-certificates",
        )),
        Component("Spawner", PYTHON),
        Component("YuiHirasawa", LAYER_SHELL + (
            "labwc", "dbus-user-session", "python3-cairo", "python3-dbus",
        ), (
            "bluez", "brightnessctl", "foot",
            "gir1.2-polkit-1.0", *GSTREAMER, "gstreamer1.0-plugins-good",
            "gstreamer1.0-pulseaudio", "network-manager", "pipewire-bin", "polkitd",
            "upower", "wireplumber", "wlr-randr", "libpam0g", "libpam-systemd",
            "python3-cffi-backend", "python3-dbus-next", "python3-gi-cairo", "python3-pywayland",
        )),
    ),
    "Production apps": (
        Component("Forum", HANDY + ("gir1.2-webkit2-4.1",), ("ca-certificates",)),
        Component("Peppy", HANDY, ("packagekit", "flatpak")),
        Component("Resonance", HANDY + GSTREAMER + (
            "gir1.2-gst-plugins-base-1.0", "gstreamer1.0-gtk3",
        ), (
            "gstreamer1.0-plugins-good", "gstreamer1.0-plugins-bad",
            "gstreamer1.0-plugins-ugly", "gstreamer1.0-libav", "gstreamer1.0-pulseaudio",
            "gstreamer1.0-alsa", "python3-zeroconf", "librsvg2-common",
        )),
        Component("YuiSettings", HANDY, (
            "bluez", "brightnessctl", "network-manager", "nm-connection-editor",
            "polkitd", "upower", "wlr-randr",
        )),
    ),
    "Internal apps": (
        Component("Deletescape UI Theme Installer", GTK),
        Component("FeedbackTest", GTK, ("feedbackd",)),
        Component("GSettingsEditor", GTK, ("gsettings-desktop-schemas",)),
        Component("NotifyTester", GTK, ("dbus-user-session",)),
    ),
    "Utilities": (
        Component("Applications installer", PYTHON, ("desktop-file-utils",)),
        Component("Cookiezi test client", GTK + ("python3-requests", "python3-zeroconf")),
        Component("Inclusive Sans installer", PYTHON, ("fontconfig", "libglib2.0-bin")),
        Component("Velocity flags initializer", PYTHON),
    ),
}


def pick(prompt, count):
    while True:
        value = input(prompt).strip()
        if value == "0":
            return None
        if value.isascii() and value.isdecimal() and len(value) <= len(str(count)):
            index = int(value)
            if 1 <= index <= count:
                return index - 1
        print(f"Enter a number from 1 to {count}, or 0.")


def install(component, full, *, dry_run):
    packages = list(dict.fromkeys(component.launch + (component.extras if full else ())))
    prefix = [] if os.geteuid() == 0 else ["sudo"]
    command = [*prefix, "apt-get", "install", "--no-install-recommends", *packages]
    print(f"\n{component.name} — {'Full' if full else 'Launch only'}", flush=True)
    if full and not component.extras:
        print("This component has the same package list for both profiles.")
    print(shlex.join(command), flush=True)
    if dry_run:
        return 0
    if not shutil.which("apt-get"):
        print("apt-get is required. This catalog targets Debian 13 (Trixie).", file=sys.stderr)
        return 1
    if prefix and not shutil.which("sudo"):
        print("Run as root or install sudo first.", file=sys.stderr)
        return 1
    try:
        return subprocess.run(command, check=False).returncode
    except OSError as error:
        print(f"Could not start APT: {error}", file=sys.stderr)
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print the APT command without running it")
    args = parser.parse_args(argv)

    print("LibitinaOS dependencies for Debian 13 (Trixie)")
    groups = list(CATALOG)
    try:
        while True:
            print("\nChoose a category")
            for index, group in enumerate(groups, start=1):
                print(f"  {index}. {group}")
            print("  0. Exit")
            group = pick("Category> ", len(groups))
            if group is None:
                return 0

            components = CATALOG[groups[group]]
            print(f"\n{groups[group]}")
            for index, component in enumerate(components, start=1):
                print(f"  {index}. {component.name}")
            print("  0. Back")
            selected = pick("Component> ", len(components))
            if selected is None:
                continue

            component = components[selected]
            print(f"\n{component.name}")
            print("  1. Launch only — startup packages. Features may fail.")
            print("  2. Full — startup packages plus feature dependencies.")
            print("  0. Back")
            profile = pick("Profile> ", 2)
            if profile is None:
                continue
            return install(component, full=profile == 1, dry_run=args.dry_run)
    except EOFError:
        print()
        return 0
    except KeyboardInterrupt:
        print()
        return 130


if __name__ == "__main__":
    sys.exit(main())
