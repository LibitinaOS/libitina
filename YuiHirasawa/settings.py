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

"""Persistent settings shared by the Yui shell and its applications."""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping


CONFIG_PATH = Path.home() / ".config" / "yui" / "config.json"
MOBILE_LAYOUT_DEFAULTS = {
    "status_bar_height": 16,
    "status_bar_padding_top": 0,
    "status_bar_padding_bottom": 0,
    "status_bar_padding_left": 0,
    "status_bar_padding_right": 0,
    "navigation_bar_height": 28,
    "navigation_bar_osk_height": 25,
    "safe_inset_top": 0,
    "safe_inset_bottom": 0,
    "safe_inset_left": 0,
    "safe_inset_right": 0,
}
MAX_NUMBERED_WORKSPACES = 9
LAUNCHER_LAYOUTS = ("grid", "list")
NANA_WORDMARKS = ("nana", "libitina", "custom", "custom_medium")
DEFAULT_CONFIG: dict[str, Any] = {
    "mobile_layout": MOBILE_LAYOUT_DEFAULTS.copy(),
    "wallpaper": "zohran", "wallpaper_enabled": True, "shell": "desktop", "software_rendering_apps": [],
    "lock_wallpaper": "zohran",
    "launcher_layout": "grid",
    "launcher_track_usage": True,
    "clock_format": "24h",
    "clock_show_seconds": False,
    "needed_workspaces": 4,
    "squeekboard_enabled": False,
    "nana_banners_only": False,
    "nana_wordmark": "libitina",
    "nana_custom_text": "",
    "enable_lille": False,
    "lille_location": "the front desk",
    "lille_ssids": [],
    "lille_bssids": [],
    "lille_require_charger": True,
    "lille_delay_seconds": 0,
    "lille_disable_screen": True,
    "lille_persist_trip": False,
    "lille_trip_value": False,
}
_MOVED_TO_VELOCITY = ("show_internal_watermark", "enable_lille_config")
WALLPAPERS = {"zohran": "zohran.png", "shibuya": "shibuya.jpg"}


def validate_wallpaper(value: str) -> str:
    if not isinstance(value, str) or not value or (value not in WALLPAPERS and not Path(value).is_absolute()):
        raise ValueError("Choose a default wallpaper or an absolute image path.")
    return value


def wallpaper_path(config=None, *, key="wallpaper") -> Path:
    value = (load_config() if config is None else config).get(key, "zohran")
    if value in WALLPAPERS:
        return Path(__file__).resolve().parent / "assets/icons/backgrounds" / WALLPAPERS[value]
    return Path(value)


def set_wallpaper(value: str, *, lock_screen: bool = False) -> None:
    value = validate_wallpaper(value)
    config = load_config()
    config["lock_wallpaper" if lock_screen else "wallpaper"] = value
    save_config(config)


SHELL_OPTIONS = ("desktop", "mobile", "tv", "watch")
CLOCK_FORMAT_OPTIONS = ("24h", "12h")


def system_clock_time(now: datetime) -> str:
    from velocity import get_choice

    config = load_config()
    seconds = config["clock_show_seconds"] and get_choice("yui_enable_timedate_seconds") == "enabled"
    return format_clock_time(now, config["clock_format"], seconds)


def format_clock_time(now: datetime, clock_format: str, show_seconds: bool = False) -> str:
    suffix = now.strftime(":%S") if show_seconds else ""
    if clock_format == "12h":
        period = now.strftime("%p") or ("AM" if now.hour < 12 else "PM")
        return f"{now.hour % 12 or 12}:{now.minute:02d}{suffix} {period}"
    return now.strftime("%H:%M") + suffix


def validate_lille(config):
    values = {}
    for key in ("lille_require_charger", "lille_disable_screen",
                "lille_persist_trip", "lille_trip_value"):
        value = config.get(key, DEFAULT_CONFIG[key])
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be a boolean")
        values[key] = value
    delay = config.get("lille_delay_seconds", 0)
    if type(delay) is not int or not 0 <= delay <= 86400:
        raise ValueError("lille_delay_seconds must be an integer from 0 to 86400")
    values['lille_delay_seconds'] = delay
    for key in ('lille_ssids', 'lille_bssids'):
        entries = config.get(key, [])
        if not isinstance(entries, list) or any(not isinstance(item, str) for item in entries):
            raise ValueError(f"{key} must be a list of strings")
        if key == 'lille_ssids':
            if any(not 1 <= len(item.encode('utf-8')) <= 32 or '\n' in item or '\r' in item
                   for item in entries):
                raise ValueError('Each SSID must contain 1–32 UTF-8 bytes without line breaks')
        else:
            entries = [item.upper() for item in entries]
            if any(not re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', item) for item in entries):
                raise ValueError('Use BSSIDs such as AA:BB:CC:DD:EE:FF')
        values[key] = list(dict.fromkeys(entries))
    return values


def validate_software_rendering_apps(app_ids: list[str]) -> list[str]:
    """Validate exact desktop IDs and remove duplicates, retaining their order."""
    if not isinstance(app_ids, list) or any(
        not isinstance(app_id, str)
        or not app_id.endswith(".desktop")
        or app_id == ".desktop"
        or "/" in app_id
        or any(character.isspace() for character in app_id)
        for app_id in app_ids
    ):
        raise ValueError("Use desktop IDs such as org.example.App.desktop, without paths or spaces.")
    return list(dict.fromkeys(app_ids))


def validate_mobile_layout(value, *, strict=True):
    """Normalize logical-pixel dimensions; tolerate bad hand edits when loading."""
    if not isinstance(value, dict):
        if strict:
            raise ValueError("mobile_layout must be an object")
        value = {}
    result = dict(value)
    for key, default in MOBILE_LAYOUT_DEFAULTS.items():
        dimension = value.get(key, default)
        minimum = 16 if key.endswith("height") else 0
        if type(dimension) is not int or not minimum <= dimension <= 512:
            if strict:
                raise ValueError(f"mobile_layout.{key} must be an integer from {minimum} to 512")
            dimension = default
        result[key] = dimension
    return result


def load_config() -> dict[str, Any]:
    """Load the Yui configuration, creating it with defaults when absent."""
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
        return copy.deepcopy(DEFAULT_CONFIG)

    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return copy.deepcopy(DEFAULT_CONFIG)

    data = data if isinstance(data, dict) else {}
    for key in _MOVED_TO_VELOCITY:
        data.pop(key, None)
    try:
        wallpaper = validate_wallpaper(data.get("wallpaper", "zohran"))
    except ValueError:
        wallpaper = "zohran"
    try:
        lock_wallpaper = validate_wallpaper(data.get("lock_wallpaper", "zohran"))
    except ValueError:
        lock_wallpaper = "zohran"
    value = data.get("wallpaper_enabled")
    shell = data.get("shell")
    clock_format = data.get("clock_format")
    needed_workspaces = data.get("needed_workspaces")
    if type(needed_workspaces) is not int or not 1 <= needed_workspaces <= MAX_NUMBERED_WORKSPACES:
        needed_workspaces = DEFAULT_CONFIG["needed_workspaces"]
    app_ids = data.get("software_rendering_apps", [])
    lille_values = {}
    for key in ('lille_ssids', 'lille_bssids', 'lille_require_charger',
                'lille_delay_seconds', 'lille_disable_screen', 'lille_persist_trip', 'lille_trip_value'):
        try:
            lille_values[key] = validate_lille({key: data.get(key, DEFAULT_CONFIG[key])})[key]
        except ValueError:
            lille_values[key] = copy.deepcopy(DEFAULT_CONFIG[key])
    try:
        app_ids = validate_software_rendering_apps(app_ids)
    except ValueError:
        app_ids = []
    launcher_layout = data.get("launcher_layout")
    launcher_track_usage = data.get("launcher_track_usage")
    return {
        **data,
        **lille_values,
        "mobile_layout": validate_mobile_layout(data.get("mobile_layout", {}), strict=False),
        "launcher_layout": launcher_layout if launcher_layout in LAUNCHER_LAYOUTS
        else DEFAULT_CONFIG["launcher_layout"],
        "launcher_track_usage": launcher_track_usage if isinstance(launcher_track_usage, bool)
        else DEFAULT_CONFIG["launcher_track_usage"],
        "wallpaper": wallpaper,
        "lock_wallpaper": lock_wallpaper,
        "wallpaper_enabled": value
        if isinstance(value, bool)
        else DEFAULT_CONFIG["wallpaper_enabled"],
        "shell": shell if shell in SHELL_OPTIONS else DEFAULT_CONFIG["shell"],
        "needed_workspaces": needed_workspaces,
        "nana_wordmark": data.get("nana_wordmark")
        if data.get("nana_wordmark") in NANA_WORDMARKS else DEFAULT_CONFIG["nana_wordmark"],
        "nana_custom_text": data.get("nana_custom_text", "")
        if isinstance(data.get("nana_custom_text"), str) else "",
        "nana_banners_only": data.get("nana_banners_only") is True,
        "clock_show_seconds": data.get("clock_show_seconds") is True,
        "clock_format": clock_format
        if clock_format in CLOCK_FORMAT_OPTIONS else DEFAULT_CONFIG["clock_format"],
        "squeekboard_enabled": data.get("squeekboard_enabled", False)
        if isinstance(data.get("squeekboard_enabled", False), bool) else False,
        "software_rendering_apps": app_ids,
        "enable_lille": data.get("enable_lille") is True,
        "lille_location": data.get("lille_location", "the front desk")
        if isinstance(data.get("lille_location", "the front desk"), str)
        and data.get("lille_location", "the front desk").strip()
        else "the front desk",
    }


def save_config(config: Mapping[str, Any]) -> None:
    """Validate and atomically save the complete Yui configuration."""
    wallpaper_enabled_value = config.get(
        "wallpaper_enabled", DEFAULT_CONFIG["wallpaper_enabled"]
    )
    if not isinstance(wallpaper_enabled_value, bool):
        raise ValueError("wallpaper_enabled must be a boolean")
    if config.get("launcher_layout", DEFAULT_CONFIG["launcher_layout"]) not in LAUNCHER_LAYOUTS:
        raise ValueError("Invalid launcher layout")
    if not isinstance(config.get("launcher_track_usage", DEFAULT_CONFIG["launcher_track_usage"]), bool):
        raise ValueError("launcher_track_usage must be a boolean")
    if not isinstance(config.get("clock_show_seconds", False), bool):
        raise ValueError("clock_show_seconds must be a boolean")
    if config.get("nana_wordmark", DEFAULT_CONFIG["nana_wordmark"]) not in NANA_WORDMARKS:
        raise ValueError("Invalid Nana wordmark")
    if not isinstance(config.get("nana_custom_text", ""), str):
        raise ValueError("Nana custom text must be a string")
    if not isinstance(config.get("nana_banners_only", False), bool):
        raise ValueError("nana_banners_only must be a boolean")
    squeekboard_enabled = config.get("squeekboard_enabled", False)
    if not isinstance(squeekboard_enabled, bool):
        raise ValueError("squeekboard_enabled must be a boolean")
    lille_enabled = config.get("enable_lille", False)
    if not isinstance(lille_enabled, bool):
        raise ValueError("enable_lille must be a boolean")
    lille_location = config.get("lille_location", "the front desk")
    if not isinstance(lille_location, str) or not lille_location.strip():
        raise ValueError("lille_location must be a nonempty string")
    mobile_layout = validate_mobile_layout(config.get("mobile_layout", {}))
    lille_values = validate_lille(config)
    wallpaper = validate_wallpaper(config.get("wallpaper", "zohran"))
    lock_wallpaper = validate_wallpaper(config.get("lock_wallpaper", "zohran"))
    shell = config.get("shell", DEFAULT_CONFIG["shell"])
    if shell not in SHELL_OPTIONS:
        raise ValueError(f"shell must be one of {', '.join(SHELL_OPTIONS)}")
    needed_workspaces = config.get("needed_workspaces", DEFAULT_CONFIG["needed_workspaces"])
    if type(needed_workspaces) is not int or not 1 <= needed_workspaces <= MAX_NUMBERED_WORKSPACES:
        raise ValueError(f"needed_workspaces must be an integer from 1 to {MAX_NUMBERED_WORKSPACES}")
    clock_format = config.get("clock_format", DEFAULT_CONFIG["clock_format"])
    if clock_format not in CLOCK_FORMAT_OPTIONS:
        raise ValueError("clock_format must be '24h' or '12h'")
    app_ids = validate_software_rendering_apps(config.get("software_rendering_apps", []))

    config = {key: value for key, value in config.items() if key not in _MOVED_TO_VELOCITY}
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=CONFIG_PATH.parent,
            prefix="config.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            json.dump(
                {**config, **lille_values, "mobile_layout": mobile_layout,
                 "wallpaper": wallpaper, "wallpaper_enabled": wallpaper_enabled_value,
                 "lock_wallpaper": lock_wallpaper,
                 "shell": shell, "needed_workspaces": needed_workspaces,
                 "clock_format": clock_format, "software_rendering_apps": app_ids,
                 "squeekboard_enabled": squeekboard_enabled,
                 "enable_lille": lille_enabled,
                 "lille_location": lille_location.strip()},
                temporary,
                indent=2,
            )
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)
        temporary_path.replace(CONFIG_PATH)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def wallpaper_enabled() -> bool:
    return load_config()["wallpaper_enabled"]


def set_wallpaper_enabled(enabled: bool) -> None:
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    config = load_config()
    config["wallpaper_enabled"] = enabled
    save_config(config)


def set_shell(shell: str) -> None:
    """Choose the shell to launch next time Yui starts."""
    if shell not in SHELL_OPTIONS:
        raise ValueError(f"shell must be one of {', '.join(SHELL_OPTIONS)}")
    config = load_config()
    config["shell"] = shell
    save_config(config)


def set_software_rendering_apps(app_ids: list[str]) -> None:
    """Choose applications that Yui should launch using software rendering."""
    app_ids = validate_software_rendering_apps(app_ids)
    config = load_config()
    config["software_rendering_apps"] = app_ids
    save_config(config)


def set_clock_format(clock_format: str) -> None:
    config = load_config()
    config["clock_format"] = clock_format
    save_config(config)


def set_clock_show_seconds(enabled: bool) -> None:
    config = load_config()
    config["clock_show_seconds"] = enabled
    save_config(config)
