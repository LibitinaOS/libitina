#!/usr/bin/env python3
# LibitinaOS HDMI-CEC control.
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


"""Raspberry Pi HDMI-CEC remote navigation and keyboard-triggered One Touch Play."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import selectors
import signal
import sys
import struct
import subprocess
import time

# Linux cec.h and input.h on Raspberry Pi OS. The kernel handles key releases
# and repeats through rc-core, without grabbing devices or injecting input.
CEC_ADAP_G_PHYS_ADDR = 0x80026101
CEC_S_MODE = 0x40046109
CEC_RECEIVE = 0xC0386106
CEC_MSG = struct.Struct("=QQIIII16s8x")
EVIOCGKEYCODE = 0x80084504
EVIOCSKEYCODE = 0x40084504
KEYMAP = {
    0x00: 28,  # Select -> Enter
    0x09: 139,  # Device root menu -> Menu
    0x0D: 1,  # Back -> Escape
    0x11: 139,  # Context menu -> Menu
    0x2C: 125,  # Samsung Exit (CEC Clear) -> Left Super
    0x71: 59,  # Blue -> F1
    0x72: 60,  # Red -> F2
    0x73: 61,  # Green -> F3
    0x74: 62,  # Yellow -> F4
    **{0x20 + digit: code for digit, code in enumerate((11, 2, 3, 4, 5, 6, 7, 8, 9, 10))},
}


def ctl(adapter, *args):
    result = subprocess.run(["cec-ctl", "-d", str(adapter), *args], capture_output=True,
                            text=True, timeout=8, env={**os.environ, "LC_ALL": "C"})
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip())
    return result.stdout


def physical_address(fd):
    raw = fcntl.ioctl(fd, CEC_ADAP_G_PHYS_ADDR, bytes(2))
    return int.from_bytes(raw, "little")


def find_adapter(paths):
    for path in paths:
        with open(path, "rb", buffering=0) as device:
            address = physical_address(device.fileno())
        if address not in (0, 0xffff):
            return path, address
    return None


class SelectHold:
    """Samsung sends Select once, then Release even for a multi-second hold."""

    def __init__(self, device):
        self.device = device
        self.deadline = None
        # Avoid rc-core's early key-up. CEC Enter (0x2b) keeps KEY_ENTER
        # advertised by the same input device while Select is unmapped.
        fcntl.ioctl(device.fd, EVIOCSKEYCODE, struct.pack("II", 0, 0))

    def update(self, pressed):
        if pressed != (self.deadline is not None):
            self.device.write(1, KEYMAP[0], int(pressed))
            self.device.syn()
        # A lost release must not leave the focused app repeating forever.
        self.deadline = time.monotonic() + 10 if pressed else None

    def close(self):
        try:
            self.update(False)
            fcntl.ioctl(self.device.fd, EVIOCSKEYCODE, struct.pack("II", 0, KEYMAP[0]))
        finally:
            self.device.close()


class Playback:
    def __init__(self, path, address):
        self.select_hold = None
        self.path = path
        self.address = address
        self.route = ".".join(f"{address:04x}")
        self.active = False
        self.last_key = float("-inf")
        self.retry = None
        info = ctl(path)
        if not re.search(r"Logical Address Mask\s*:\s*0x0000", info) and "'LibitinaOS'" not in info:
            raise RuntimeError(f"{path} already configured by another application")
        if "'LibitinaOS'" not in info or "Allow RC Passthrough" not in info:
            ctl(path, "--playback", "--osd-name", "LibitinaOS")
        self.device = open(path, "r+b", buffering=0)
        os.set_blocking(self.device.fileno(), False)
        # Non-exclusive initiator + follower, preserving kernel RC passthrough.
        fcntl.ioctl(self.device, CEC_S_MODE, struct.pack("I", 0x11))
        print(f"LibitinaOS playback on {path} at {self.route}", flush=True)

    def announce(self, wake=False):
        args = ["-t0", "--image-view-on"] if wake else []
        ctl(self.path, "-s", *args, "--active-source", f"phys-addr={self.route}")
        self.active = True
        self.activate_menu()

    def activate_menu(self):
        ctl(self.path, "-s", "-t0", "--menu-status", "menu-state=activated")

    def key_pressed(self, now):
        # A burst of typing should only send one wake request.
        previous, self.last_key = self.last_key, now
        if self.active and now - previous < 5:
            return
        self.announce(wake=True)
        # Some TVs ignore the source announcement until their panel wakes.
        self.retry = now + 3

    def receive(self):
        raw = fcntl.ioctl(self.device, CEC_RECEIVE, bytes(CEC_MSG.size))
        _, _, length, _, _, _, data = CEC_MSG.unpack(raw)
        self.handle(data[:length])

    def handle(self, message):
        if len(message) < 2:
            return
        source, opcode = message[0] >> 4, message[1]
        if self.select_hold and opcode in (0x44, 0x45, 0x36):
            self.select_hold.update(opcode == 0x44 and message[2:3] == b"\x00")
        if opcode == 0x8f:  # Give Device Power Status
            ctl(self.path, "-s", "-t", str(source), "--report-power-status", "pwr-state=on")
        elif opcode == 0x8d:  # Menu Request
            state = "deactivated" if message[2:] == b"\x01" else "activated"
            ctl(self.path, "-s", "-t", str(source), "--menu-status", f"menu-state={state}")
        elif opcode == 0x85 and self.active:  # Request Active Source
            self.announce()
        elif opcode == 0x36:  # Standby
            self.active = False
            self.retry = None
        elif opcode in (0x80, 0x81, 0x82, 0x86) and len(message) >= 4:
            # Routing Change ends with the new address. Never fight a user
            # switching away to another input, even during a delayed wake.
            self.active = int.from_bytes(message[-2:], "big") == self.address
            self.retry = None
            if self.active and opcode == 0x86:  # Set Stream Path
                self.announce()


def remote_rule():
    """Expose the remapped keys before libinput caches device capabilities."""
    from evdev import ecodes

    fields = ['ACTION=="add"', 'SUBSYSTEM=="input"', 'KERNEL=="event*"',
              'ATTRS{name}=="vc4-hdmi-[0-9]*"', 'ATTRS{phys}=="vc4-hdmi-*/input0"']
    for scan, code in sorted(KEYMAP.items()):
        name = ecodes.KEY[code].removeprefix("KEY_").lower()
        fields.append(f'ENV{{KEYBOARD_KEY_{scan:x}}}="{name}"')
    fields.append('IMPORT{builtin}="keyboard"')
    return ", ".join(fields)


def map_remote(device):
    for scan, key in KEYMAP.items():
        current = fcntl.ioctl(device.fd, EVIOCGKEYCODE, struct.pack("II", scan, 0))
        if struct.unpack("II", current)[1] != key:
            fcntl.ioctl(device.fd, EVIOCSKEYCODE, struct.pack("II", scan, key))


def discover(selector, seen, playback):
    from evdev import InputDevice, ecodes, list_devices

    paths = set(list_devices())
    seen.intersection_update(paths)
    for path in paths - seen:
        try:
            device = InputDevice(path)
        except OSError:
            continue
        try:
            if re.fullmatch(r"vc4-hdmi-\d+", device.name):
                map_remote(device)
                parent = Path("/sys/class/input", Path(path).name, "device/device/device")
                if (parent / playback.path.name).exists() and playback.select_hold is None:
                    playback.select_hold = SelectHold(device)
                    device = None
            else:
                keys = device.capabilities().get(ecodes.EV_KEY, [])
                if ecodes.KEY_A in keys or ecodes.KEY_UP in keys or ecodes.BTN_GAMEPAD in keys:
                    selector.register(device, selectors.EVENT_READ, path)
                    device = None
            seen.add(path)
        finally:
            if device is not None:
                device.close()


def serve(playback):
    from evdev import ecodes

    playback.activate_menu()
    seen = set()
    refresh = 0
    with playback.device, selectors.DefaultSelector() as selector:
        selector.register(playback.device, selectors.EVENT_READ)
        try:
            while True:
                now = time.monotonic()
                if now >= refresh:
                    if physical_address(playback.device.fileno()) != playback.address:
                        return
                    discover(selector, seen, playback)
                    refresh = now + 2
                if playback.retry is not None and now >= playback.retry:
                    playback.retry = None
                    playback.announce()
                deadline = min(refresh, playback.retry or refresh)
                hold = playback.select_hold
                if hold and hold.deadline is not None:
                    if now >= hold.deadline:
                        hold.update(False)
                    else:
                        deadline = min(deadline, hold.deadline)
                for key, _ in selector.select(max(0, deadline - time.monotonic())):
                    if key.fileobj is playback.device:
                        playback.receive()
                        continue
                    try:
                        events = list(key.fileobj.read())
                    except OSError:
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                        seen.discard(key.data)
                        continue
                    if any(event.type == ecodes.EV_KEY and event.value == 1 for event in events):
                        playback.key_pressed(time.monotonic())
        finally:
            if playback.select_hold:
                playback.select_hold.close()
            for key in selector.get_map().values():
                if key.fileobj is not playback.device:
                    key.fileobj.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=Path, help="Use a specific adapter such as /dev/cec0")
    parser.add_argument("--activate", action="store_true", help="Wake the TV and select the Pi once")
    parser.add_argument("--udev-rule", action="store_true", help="Print the HDMI remote key mapping rule")
    args = parser.parse_args()
    if args.udev_rule:
        print(remote_rule())
        return
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        adapter = find_adapter([args.device] if args.device else sorted(Path("/dev").glob("cec[0-9]*")))
        if adapter:
            playback = Playback(*adapter)
            if args.activate:
                with playback.device:
                    playback.announce(wake=True)
                return
            serve(playback)
        elif args.activate:
            raise SystemExit("No connected HDMI-CEC adapter")
        time.sleep(2)


if __name__ == "__main__":
    main()
