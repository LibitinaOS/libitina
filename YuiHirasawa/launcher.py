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

"""Supervise the Yui shell and its services for a Wayland session."""

import argparse
import fcntl
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import uuid

from settings import load_config
from velocity import get_choice

ROOT = Path(__file__).resolve().parent
RESTART_DELAY = 1.0
DRNAOMI_MAX_ATTEMPTS = 15


def journal_stream(priority):
    stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        stream.connect('/run/systemd/journal/stdout')
        # journald's stdout stream protocol: identifier, unit, priority,
        # level-prefix, forward-to-syslog, forward-to-kmsg, forward-to-console.
        stream.sendall(f'yui\n\n{priority}\n0\n0\n0\n0\n'.encode())
        return stream
    except OSError:
        stream.close()
        raise


def connect_journal():
    """Attach streams without replacing the session with a fallible logger."""
    if os.environ.get('YUI_JOURNAL_CONNECTED') == '1':
        return
    streams, saved = [], []
    try:
        # Connect both before changing either descriptor. Logging is optional.
        streams.append(journal_stream(6))
        streams.append(journal_stream(3))
        sys.stdout.flush()
        sys.stderr.flush()
        saved.append(os.dup(1))
        saved.append(os.dup(2))
        os.dup2(streams[0].fileno(), 1)
        os.dup2(streams[1].fileno(), 2)
    except OSError as exc:
        for descriptor, original in zip((1, 2), saved):
            os.dup2(original, descriptor)
        print(f'Yui: journal unavailable ({exc}); keeping stdout/stderr',
              file=sys.stderr, flush=True)
    else:
        os.environ['YUI_JOURNAL_CONNECTED'] = '1'
        os.environ['PYTHONUNBUFFERED'] = '1'
    finally:
        for stream in streams:
            stream.close()
        for descriptor in saved:
            os.close(descriptor)


def prepare_clients():
    # Pi OS and X11 greeters can export GDK_BACKEND=x11. Layer-shell clients
    # must connect to the compositor which launched this supervisor.
    if os.environ.get('WAYLAND_DISPLAY'):
        os.environ['GDK_BACKEND'] = 'wayland'
        os.environ['XDG_SESSION_TYPE'] = 'wayland'
    if not os.environ.get('DBUS_SESSION_BUS_ADDRESS'):
        command = ['dbus-run-session', '--', sys.executable,
                   str(Path(__file__).resolve()), *sys.argv[1:]]
        os.execvp(command[0], command)


def is_raspberry_pi():
    try:
        compatible = Path("/proc/device-tree/compatible").read_bytes()
    except OSError:
        return False
    return any(board.startswith(b"raspberrypi,") for board in compatible.split(b"\0"))


def terminate_group(child, sig=signal.SIGKILL):
    try:
        os.killpg(child.pid, sig)
    except ProcessLookupError:
        pass


def supervise(commands):
    """Restart exited children, and reap every child when the session stops."""
    stopping = False
    children = {}
    retry_at = {}
    naomi_attempts = 0
    from lille import protection_triggered

    def schedule_retry(name, reason):
        if name == "DrNaomi" and naomi_attempts >= DRNAOMI_MAX_ATTEMPTS:
            retry_at[name] = float("inf")
            action = f"giving up after {naomi_attempts} attempts"
        else:
            retry_at[name] = time.monotonic() + RESTART_DELAY
            action = "restarting"
        print(f"Yui: {name} {reason}; {action}", file=sys.stderr, flush=True)

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    try:
        while not stopping:
            for name, command in commands.items():
                child = children.get(name)
                if name == "squeekboard" and protection_triggered():
                    if child is not None and child.poll() is None:
                        child.terminate()
                    continue
                if child is not None:
                    status = child.poll()
                    if status is None:
                        continue
                    if name == "polkit_agent.py" and status == 0:
                        # Registration can be unavailable or owned by another agent.
                        del children[name]
                        retry_at[name] = float("inf")
                        continue
                    if name == "launcher":
                        terminate_group(child)
                    del children[name]
                    schedule_retry(name, f"exited ({status})")
                if time.monotonic() >= retry_at.get(name, 0):
                    if name == "DrNaomi":
                        naomi_attempts += 1
                    try:
                        children[name] = subprocess.Popen(command, cwd=ROOT, start_new_session=(name == "launcher"))
                        print(f"Yui: started {name} (PID {children[name].pid})", file=sys.stderr, flush=True)
                    except OSError as exc:
                        schedule_retry(name, f"could not start ({exc})")
            time.sleep(0.1)
    finally:
        for name, child in children.items():
            if name == "launcher":
                terminate_group(child, signal.SIGTERM)
            elif child.poll() is None:
                child.terminate()
        deadline = time.monotonic() + 7
        for child in children.values():
            try:
                child.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                if "launcher" in commands:
                    terminate_group(child)
                else:
                    child.kill()
                child.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", action="store_true", help="start the Labwc login session")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    # workaround a stupid fking lightdm bug
    parser.add_argument(
        "--nested",
        action="store_true",
        help="start Labwc inside an existing display server",
    )
    args = parser.parse_args()
    connect_journal()
    # Shared by all workers, retained across their restarts for this session.
    os.environ.setdefault("YUI_LILLE_SESSION", uuid.uuid4().hex)
    if args.session:
        from labwc_session import main as run_session
        return run_session()
    prepare_clients()
    if args.worker:
        config = load_config()
        commands = {name: [sys.executable, str(ROOT / name)]
                    for name in ("notification.py", "main.py", "displays.py", "polkit_agent.py")}
        commands["DrNaomi"] = [sys.executable, str(ROOT.parent / "DrNaomi" / "main.py")]
        if is_raspberry_pi():
            commands["EbenEvergarden"] = [sys.executable, str(ROOT / "EbenEvergarden" / "main.py")]
        if config["squeekboard_enabled"]:
            commands["squeekboard"] = ["squeekboard"]
        if get_choice("yui_integrate_sherlock") == "enabled" and get_choice("yui_autostart_sherlock") == "enabled":
            commands["Sherlock"] = [sys.executable, str(ROOT.parent / "Sherlock" / "main.py")]
        if get_choice("yui_integrate_openwidgets") == "enabled" and get_choice("yui_autostart_openwidgets") == "enabled":
            commands["OpenWidgets"] = [sys.executable, str(ROOT.parent / "OpenWidgets" / "server_only.py")]
        if config["shell"] == "tv" and get_choice("nana_launch_cookiezi") == "enabled":
            commands["Cookiezi"] = [sys.executable, str(ROOT.parent / "Cookiezi" / "main.py")]
        return supervise(commands)

    # Hold the lock in the supervisor so a restarted worker cannot race autostart.
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/yui-{os.getuid()}")
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    display = Path(os.environ.get("WAYLAND_DISPLAY") or "default").name
    with (runtime / f"yui-launcher-{display}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        return supervise({"launcher": [sys.executable, str(Path(__file__).resolve()), "--worker"]})


if __name__ == "__main__":
    raise SystemExit(main())
