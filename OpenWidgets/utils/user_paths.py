# OpenWidgets - a desktop widget and news panel.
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

"""Per-user paths for OpenWidgets settings and cached data."""

import json
import logging
import os
from pathlib import Path
import tempfile


def _environment_directory(name: str, fallback: Path) -> Path:
    value = Path(os.environ.get(name) or "")
    return value if value.is_absolute() else fallback


if os.name == "nt":
    config_base = _environment_directory("APPDATA", Path.home() / "AppData" / "Roaming")
    cache_base = _environment_directory("LOCALAPPDATA", Path.home() / "AppData" / "Local")
    config_dir = config_base / "OpenWidgets"
    cache_dir = cache_base / "OpenWidgets" / "Cache"
else:
    config_dir = _environment_directory("XDG_CONFIG_HOME", Path.home() / ".config") / "openwidgets"
    cache_dir = _environment_directory("XDG_CACHE_HOME", Path.home() / ".cache") / "openwidgets"

CONFIG_PATH = str(config_dir / "config.json")
USERFEED_CONFIG_PATH = str(config_dir / "userfeedconfig.json")


def write_config(path: str, raw: str, *, replace: bool = True) -> None:
    """Publish complete settings, using a separate temporary file per writer."""
    target = Path(path)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=target.parent, delete=False,
    )
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(raw + "\n")
        if replace:
            temporary.replace(target)
        else:
            target.hardlink_to(temporary)
    finally:
        temporary.unlink(missing_ok=True)


def migrate_legacy_configs() -> None:
    installation = Path(__file__).resolve().parents[1]
    for path in (CONFIG_PATH, USERFEED_CONFIG_PATH):
        target = Path(path)
        legacy = installation / target.name
        marker = target.with_name(f".{target.name}.migrated")
        try:
            if marker.exists() or not legacy.is_file():
                continue
            if hasattr(os, "getuid") and legacy.stat().st_uid != os.getuid():
                continue
            if not target.exists():
                raw = legacy.read_text(encoding="utf-8")
                if not isinstance(json.loads(raw), dict):
                    continue
                try:
                    write_config(path, raw.rstrip(), replace=False)
                except FileExistsError:
                    pass
            marker.touch(mode=0o600, exist_ok=True)
        except (OSError, ValueError) as error:
            logging.getLogger(__name__).warning("Could not migrate %s: %s", legacy, error)


migrate_legacy_configs()
