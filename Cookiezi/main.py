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

import os
import json
import socket
import subprocess
import tempfile
import threading
import atexit
import time
import uuid

from pathlib import Path
from urllib.parse import urlparse
from flask import Flask, request, jsonify
from zeroconf import Zeroconf, ServiceInfo

PORT = 17217
HOSTNAME = socket.gethostname()
DEVICE_NAME = f"{HOSTNAME}"

TEMP_DIR = tempfile.TemporaryDirectory(prefix="cookiezi-")
MEDIA_DIR = Path(TEMP_DIR.name)
IPC_SOCKET = str(MEDIA_DIR / "mpv.sock")

app = Flask(__name__)
lock = threading.RLock()

player = None
current_media = None
current_file = None

zeroconf = None
service_info = None


def get_local_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("224.0.0.251", 5353))
        return s.getsockname()[0]


def discoverable():
    global zeroconf, service_info

    ip = get_local_ip()

    service_info = ServiceInfo(
        "_cookiezi._tcp.local.",
        f"{DEVICE_NAME}._cookiezi._tcp.local.",
        addresses=[socket.inet_aton(ip)],
        port=PORT,
        properties={
            "name": DEVICE_NAME,
            "version": "1.0",
            "protocol": "http",
            "player": "mpv"
        },
        server=f"{HOSTNAME}.local."
    )

    zeroconf = Zeroconf()
    zeroconf.register_service(service_info)

    print(f"Device: {DEVICE_NAME}")
    print(f"Address: http://{ip}:{PORT}")
    print("mDNS service: _cookiezi._tcp.local.")


def is_playing():
    return player is not None and player.poll() is None


def mpv_command(*args):
    with lock:
        if not is_playing():
            raise RuntimeError("No active playback")

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            s.connect(IPC_SOCKET)

            payload = {
                "command": list(args),
                "request_id": 1
            }

            s.sendall(
                (json.dumps(payload) + "\n").encode()
            )

            with s.makefile("rb") as stream:
                for line in stream:
                    response = json.loads(line)

                    if response.get("request_id") == 1:
                        if response.get("error") != "success":
                            raise RuntimeError(
                                response.get("error")
                            )

                        return response.get("data")

            raise RuntimeError("mpv disconnected")


def stop_player():
    global player, current_media, current_file

    with lock:
        if is_playing():
            player.terminate()

            try:
                player.wait(timeout=3)
            except subprocess.TimeoutExpired:
                player.kill()
                player.wait()

        player = None
        current_media = None

        Path(IPC_SOCKET).unlink(missing_ok=True)

        if current_file:
            Path(current_file).unlink(missing_ok=True)
            current_file = None


def play_media(source, label=None, uploaded=False):
    global player, current_media, current_file

    with lock:
        stop_player()

        current_media = label or source
        current_file = source if uploaded else None

        try:
            player = subprocess.Popen([
                "mpv",
                "--no-config",
                "--fullscreen",
                "--force-window=yes",
                "--image-display-duration=inf",
                "--input-default-bindings=yes",
                f"--input-ipc-server={IPC_SOCKET}",
                "--",
                source
            ])

            for _ in range(50):
                if player.poll() is not None:
                    raise RuntimeError("mpv exited unexpectedly")

                if Path(IPC_SOCKET).exists():
                    return

                time.sleep(0.1)

            raise RuntimeError("mpv IPC startup timed out")

        except Exception:
            stop_player()
            raise


@app.errorhandler(RuntimeError)
@app.errorhandler(OSError)
def handle_error(error):
    return jsonify({
        "success": False,
        "error": str(error)
    }), 409


@app.get("/")
def info():
    return jsonify({
        "name": DEVICE_NAME,
        "version": "1.0",
        "player": "mpv",
        "playing": is_playing(),
        "capabilities": [
            "url",
            "upload",
            "pause",
            "resume",
            "seek",
            "volume",
            "stop"
        ]
    })


@app.post("/cast")
def cast():
    data = request.get_json(silent=True) or {}
    url = data.get("url")

    if not isinstance(url, str):
        return jsonify(error="Missing URL"), 400

    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return jsonify(error="Invalid HTTP/HTTPS URL"), 400

    play_media(url)

    return jsonify(success=True, media=url)


@app.post("/upload")
def upload():
    if "file" not in request.files:
        return jsonify(error="Missing file"), 400

    file = request.files["file"]
    filename = Path(file.filename or "media").name
    suffix = Path(filename).suffix

    destination = MEDIA_DIR / f"{uuid.uuid4().hex}{suffix}"

    try:
        file.save(destination)

        play_media(
            str(destination),
            label=filename,
            uploaded=True
        )
    except Exception:
        destination.unlink(missing_ok=True)
        raise

    return jsonify(success=True, media=filename)


@app.post("/pause")
def pause():
    mpv_command("set_property", "pause", True)
    return jsonify(success=True)


@app.post("/unpause")
def resume():
    mpv_command("set_property", "pause", False)
    return jsonify(success=True)

@app.post("/seek")
def seek():
    data = request.get_json(silent=True) or {}
    seconds = data.get("seconds")
    mode = data.get("mode", "relative")

    if not isinstance(seconds, (int, float)):
        return jsonify(error="Invalid seconds"), 400

    if mode not in ("relative", "absolute"):
        return jsonify(error="Invalid seek mode"), 400

    mpv_command("seek", seconds, mode)

    return jsonify(success=True)


@app.post("/volume")
def volume():
    data = request.get_json(silent=True) or {}
    value = data.get("volume")

    if not isinstance(value, (int, float)):
        return jsonify(error="Invalid volume"), 400

    if not 0 <= value <= 100:
        return jsonify(error="Volume must be 0-100"), 400

    mpv_command("set_property", "volume", value)

    return jsonify(success=True)


@app.post("/stop")
def stop():
    stop_player()
    return jsonify(success=True)


@app.get("/status")
def status():
    with lock:
        if not is_playing():
            return jsonify(playing=False)

        result = {
            "playing": True,
            "media": current_media
        }

        properties = {
            "paused": "pause",
            "position": "time-pos",
            "duration": "duration",
            "volume": "volume",
            "title": "media-title"
        }

        for key, prop in properties.items():
            try:
                result[key] = mpv_command(
                    "get_property", prop
                )
            except (RuntimeError, OSError):
                result[key] = None

        return jsonify(result)


@atexit.register
def cleanup():
    stop_player()

    if zeroconf:
        if service_info:
            zeroconf.unregister_service(service_info)

        zeroconf.close()

    TEMP_DIR.cleanup()


if __name__ == "__main__":
    discoverable()

    app.run(
        host="0.0.0.0",
        port=PORT,
        threaded=True,
        use_reloader=False
    )