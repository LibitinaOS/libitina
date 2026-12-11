#!/usr/bin/env python3
# DeNura - LibitinaOS branding for Nura-based systems.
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


import argparse
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path


OS_RELEASE = Path("/etc/os-release")
BACKUP = Path("/etc/os-release-backup")
CONSOLE_BANNERS = {
    Path("/etc/issue"): "{pretty_name} \\n \\l\n\n",
    Path("/etc/issue.net"): "{pretty_name}\n",
}


def banner_backup_path(path: Path, os_release_backup: Path) -> Path:
    suffix = os_release_backup.name.removeprefix(BACKUP.name)
    return os_release_backup.with_name(f"{path.name}-backup{suffix}")


def parse_os_release(path: Path) -> dict[str, str]:
    """Read an os-release file into a dictionary."""
    values = {}

    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()

            if not line or line.startswith("#") or "=" not in line:
                continue

            key, value = line.split("=", 1)
            value = value.strip()

            if (
                len(value) >= 2
                and value[0] == value[-1]
                and value[0] in ('"', "'")
            ):
                value = value[1:-1]

            values[key] = value

    return values

def get_org_name_for_pretty_name(string):
    if string == "postmarketOS":
        return "Nura"
    elif string == "Nura":
        return "Nura"
    elif string == "Debian GNU/Linux":
        return "Debian"
    else:
        return string

def get_org_name_for_id_name(string):
    if string == "postmarketos":
        return "nura"
    else:
        return string


def get_backup_path() -> Path:
    """
    Return /etc/os-release-backup if it does not exist.

    Otherwise, return a timestamped backup path such as:
    /etc/os-release-backup-2026-09-27T18-50-31Z
    """

    if not BACKUP.exists():
        return BACKUP

    timestamp = (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
        .replace(":", "-")
    )

    backup_path = Path(f"{BACKUP}-{timestamp}")

    # Extremely unlikely, but avoid overwriting a backup if this script
    # somehow runs multiple times within the same second.
    counter = 1

    while backup_path.exists():
        backup_path = Path(f"{BACKUP}-{timestamp}-{counter}")
        counter += 1

    return backup_path


def find_latest_backup() -> Path | None:
    """
    Find the newest available os-release backup.

    Timestamped backups are preferred based on modification time.
    """

    backups = []

    if BACKUP.exists():
        backups.append(BACKUP)

    backups.extend(
        path
        for path in BACKUP.parent.glob(f"{BACKUP.name}-*")
        if path.is_file()
    )

    if not backups:
        return None

    return max(backups, key=lambda path: path.stat().st_mtime)


def revert():
    """Restore /etc/os-release from the newest available backup."""

    backup = find_latest_backup()

    if backup is None:
        raise SystemExit("No os-release backup was found.")

    shutil.copy2(backup, OS_RELEASE)
    OS_RELEASE.chmod(0o644)
    for path in CONSOLE_BANNERS:
        banner_backup = banner_backup_path(path, backup)
        if banner_backup.exists():
            shutil.copy2(banner_backup, path)
            path.chmod(0o644)

    print(f"Restored {OS_RELEASE} from:")
    print(backup)


def rebrand():
    if not OS_RELEASE.exists():
        raise SystemExit("/etc/os-release does not exist.")

    # Read information from the current OS before replacing the file.
    old = parse_os_release(OS_RELEASE)

    old_pretty_name = old.get("PRETTY_NAME", "")
    old_name = old.get("NAME", "")
    old_version_id = old.get("VERSION_ID", "")
    old_version = old.get("VERSION", old_version_id)
    old_version_codename = old.get("VERSION_CODENAME", "")
    old_id = old.get("ID", "")
    old_id_like = old.get("ID_LIKE", "")
    display_version = old_version_id or old_version or old_version_codename
    base_name = get_org_name_for_pretty_name(old_name)
    # Raspberry Pi OS images use Debian or Raspbian release metadata.
    if old_id in ("debian", "raspbian") and OS_RELEASE.with_name("rpi-issue").is_file():
        base_name = "Raspberry Pi OS"
    base_display_name = " ".join(
        part for part in (base_name, display_version) if part
    )
    pretty_name = f"LibitinaOS ({base_display_name})"
    id_like = " ".join(part for part in (old_id, old_id_like) if part)
    codename_line = (
        f'VERSION_CODENAME="{old_version_codename}"\n'
        if old_version_codename else ""
    )

    # Create a backup every time the script rebrands the installation.
    backup_path = get_backup_path()

    shutil.copy2(OS_RELEASE, backup_path)
    for path in CONSOLE_BANNERS:
        if path.exists():
            shutil.copy2(path, banner_backup_path(path, backup_path))

    print(f"Backed up existing os-release to:")
    print(backup_path)
    print()

    # ============================================================
    # OS BRANDING
    #
    # This f-string becomes the complete /etc/os-release file.
    #
    # Information from the old file can be inserted anywhere using
    # the variables defined above.
    # ============================================================

    new_os_release = f"""PRETTY_NAME="{pretty_name}"
NAME="LibitinaOS"
VERSION_ID="{old_version_id}"
VERSION="{old_version}"
{codename_line}ID="libitina-{get_org_name_for_id_name(old_id)}"
ID_LIKE="{id_like}"
LOGO="libitina-logo"
ANSI_COLOR="1;35"

BASE_PRETTY_NAME={old_pretty_name}
BASE_NAME={old_name}
BASE_VERSION_ID={old_version_id}
BASE_VERSION={old_version}
BASE_ID={old_id}
BASE_ID_LIKE={old_id_like}
"""

    OS_RELEASE.write_text(new_os_release, encoding="utf-8")
    OS_RELEASE.chmod(0o644)
    for path, banner in CONSOLE_BANNERS.items():
        if banner_backup_path(path, backup_path).exists():
            path.write_text(banner.format(pretty_name=pretty_name), encoding="utf-8")
            path.chmod(0o644)

    print("Rebranding complete.")
    print()
    print(new_os_release)


def main():
    parser = argparse.ArgumentParser(
        description="Rebrand an existing Linux installation."
    )

    parser.add_argument(
        "--revert",
        action="store_true",
        help="restore /etc/os-release from the newest backup",
    )

    args = parser.parse_args()

    if os.geteuid() != 0:
        raise SystemExit("This script must be run as root.")

    if args.revert:
        revert()
    else:
        rebrand()


if __name__ == "__main__":
    main()
