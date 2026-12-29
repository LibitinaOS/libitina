
#!/usr/bin/env python3
# Sherlock - search indexer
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


import asyncio
import configparser
import logging
import os
import re
from pathlib import Path
import mimetypes
from dbus_next import Variant
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method


BUS_NAME = "org.sherlock.Search"
OBJECT_PATH = "/org/sherlock/Search"
INTERFACE_NAME = "org.sherlock.Search"

MAX_RESULTS = 50
REFRESH_INTERVAL = 300

HOME = Path.home()

XDG_CONFIG_HOME = Path(
    os.environ.get("XDG_CONFIG_HOME", HOME / ".config")
)

XDG_DATA_HOME = Path(
    os.environ.get("XDG_DATA_HOME", HOME / ".local/share")
)

XDG_DATA_DIRS = [
    Path(directory)
    for directory in os.environ.get(
        "XDG_DATA_DIRS",
        "/usr/local/share:/usr/share"
    ).split(":")
    if directory
]

logging.basicConfig(
    level=logging.DEBUG,
    format="(%(filename)s:%(lineno)d) %(asctime)s [%(levelname)s] %(funcName)s: %(message)s"
)

log = logging.getLogger("sherlock")


def get_xdg_folders():
    """Read configured XDG user directories."""

    defaults = {
        "DESKTOP": HOME / "Desktop",
        "DOCUMENTS": HOME / "Documents",
        "DOWNLOAD": HOME / "Downloads",
        "MUSIC": HOME / "Music",
        "PICTURES": HOME / "Pictures",
        "VIDEOS": HOME / "Videos",
        "TEMPLATES": HOME / "Templates",
        "PUBLICSHARE": HOME / "Public"
    }

    config_file = XDG_CONFIG_HOME / "user-dirs.dirs"

    if config_file.is_file():
        for line in config_file.read_text(
            encoding="utf-8",
            errors="replace"
        ).splitlines():

            match = re.match(
                r'^XDG_(\w+)_DIR="(.*)"$',
                line.strip()
            )

            if not match:
                continue

            name, value = match.groups()

            value = value.replace("${HOME}", str(HOME))
            value = value.replace("$HOME", str(HOME))

            defaults[name] = Path(value).expanduser()

    return sorted({
        path
        for path in defaults.values()
        if path.is_dir() and path.resolve() != HOME.resolve()
    })


def get_application_folders():
    """Return application directories in XDG priority order."""

    return [
        XDG_DATA_HOME / "applications",
        HOME / ".local" / "share" / "applications",
        *[
            directory / "applications"
            for directory in XDG_DATA_DIRS
        ]
    ]


def read_desktop_entry(path, desktop_id):
    """Convert a desktop entry into a search result."""

    parser = configparser.ConfigParser(
        interpolation=None,
        strict=False
    )

    parser.optionxform = str

    try:
        parser.read(path, encoding="utf-8")

        entry = parser["Desktop Entry"]

        if entry.get("Type") != "Application":
            return None

        if entry.getboolean("Hidden", fallback=False):
            return None

        if entry.getboolean("NoDisplay", fallback=False):
            return None

        name = entry.get("Name", "").strip()

        if not name:
            return None

        return {
            "id": desktop_id,
            "type": "application",
            "name": name,
            "description": entry.get("Comment", ""),
            "icon": entry.get("Icon", "application-x-executable"),
            "path": str(path),
            "exec": entry.get("Exec", ""),
            "keywords": entry.get("Keywords", ""),
            "uri": path.absolute().as_uri()
        }

    except (OSError, ValueError, KeyError, configparser.Error):
        return None


def index_applications():
    """Index installed desktop applications."""

    applications = []
    seen = set()

    for directory in get_application_folders():
        if not directory.is_dir():
            continue

        for path in directory.rglob("*.desktop"):
            desktop_id = str(
                path.relative_to(directory)
            ).replace("/", "-")

            if desktop_id in seen:
                continue

            seen.add(desktop_id)

            entry = read_desktop_entry(path, desktop_id)

            if entry:
                applications.append(entry)

    return applications


def index_files():
    """Recursively index files in XDG user directories."""

    files = []
    seen = set()

    for directory in get_xdg_folders():
        log.info("Indexing %s", directory)

        for root, dirs, filenames in os.walk(
            directory,
            followlinks=False
        ):
            # Ignore hidden directories.
            dirs[:] = [
                name for name in dirs
                if not name.startswith(".")
            ]

            for filename in filenames:
                if filename.startswith("."):
                    log.debug(f"{filename} is hidden, ignoring")
                    continue
                else:
                    log.debug(f"{filename} is not hidden, continue")

                path = Path(root) / filename
                path_string = str(path)


                # Ignore files without a recognized MIME type.
                mime_type, _ = mimetypes.guess_type(path_string)

                if mime_type is None:
                    log.debug(f"{path_string} mime type is empty, ignoring")
                    continue
                else:
                    log.debug(f"{path_string} mime type is {mime_type}, contining")

                if path_string in seen:
                    log.debug(f"we already have {path_string}, won't add again")
                    continue

                seen.add(path_string)

                files.append({
                    "id": path_string,
                    "type": "file",
                    "name": filename,
                    "description": str(path.parent),
                    "icon": "text-x-generic",
                    "path": path_string,
                    "uri": path.absolute().as_uri()
                })

    return files

def score_result(result, query):
    """Calculate a basic relevance score."""

    name = result["name"].casefold()
    query = query.casefold()

    # log.debug(f"result name is {name}, query is {query}, asked to score")

    if name == query:
        log.debug(f"{query} matches {name}, returning a 100")
        return 100

    if result["type"] == "application":
        log.debug(f"{name} is an application, so doing app specific checks (p1)")
        keywords = result.get("keywords", "").casefold()
        description = result.get("description", "").casefold()

        if query in keywords:
            log.debug(f"{query} is in {keywords}, returning a 90")
            return 90

        if query in description:
            log.debug(f"{query} is in {description}, returning a 75")
            return 75

    if name.startswith(query):
        log.debug(f"{name} starts with {query}, returning a 80")
        return 80

    if query in name:
        log.debug(f"{query} is in {name}, returning a 70")
        return 70

    if result["type"] == "application":
        log.debug(f"{name} is an application, so doing app specific checks (p2)")
        fields = (name, keywords, description)
        if all(any(word in field for field in fields) for word in query.split()):
            log.debug(f"{query} word in {fields}, returning a 45")
            return 45

    # log.debug(f"all checks for q={query} n={name} did not return, returning a 0")
    return 0


def serialize_result(result, score):
    """Convert a result into a D-Bus a{sv} dictionary."""

    serialized = {
        key: Variant("s", value)
        for key, value in result.items()
    }

    serialized["score"] = Variant("u", score)

    return serialized


class SearchEngine:

    def __init__(self):
        self.applications = []
        self.files = []
        self.refresh_lock = asyncio.Lock()

    async def refresh(self):
        async with self.refresh_lock:
            log.info("Refreshing search index")

            applications, files = await asyncio.gather(
                asyncio.to_thread(index_applications),
                asyncio.to_thread(index_files)
            )

            self.applications = applications
            self.files = files

            total = len(applications) + len(files)

            log.info(
                "Indexed %d applications and %d files",
                len(applications),
                len(files)
            )

            return total

    def search(self, query, category=None):
        query = query.strip()

        if not query:
            return []

        if category == "application":
            entries = self.applications

        elif category == "file":
            entries = self.files

        else:
            entries = self.applications + self.files

        results = []

        lowScoreLimitCount = 0

        for entry in entries:
            score = score_result(entry, query)

            if score and score > 0:
                if score <= 70:
                    if lowScoreLimitCount > 44:
                        continue
                    else:
                        lowScoreLimitCount += 1
                results.append((score, entry))

        results.sort(
            key=lambda item: (
                -item[0],
                item[1]["type"] != "application",
                item[1]["name"].casefold()
            )
        )

        return [
            serialize_result(entry, score)
            for score, entry in results[:MAX_RESULTS]
        ]


class SearchService(ServiceInterface):

    def __init__(self, engine):
        super().__init__(INTERFACE_NAME)
        self.engine = engine

    @method()
    async def Search(self, query: "s") -> "aa{sv}":
        return await asyncio.to_thread(
            self.engine.search,
            query
        )

    @method()
    async def SearchApplications(self, query: "s") -> "aa{sv}":
        return await asyncio.to_thread(
            self.engine.search,
            query,
            "application"
        )

    @method()
    async def SearchFiles(self, query: "s") -> "aa{sv}":
        return await asyncio.to_thread(
            self.engine.search,
            query,
            "file"
        )

    @method()
    async def Refresh(self) -> "u":
        return await self.engine.refresh()

    @method()
    def GetStatistics(self) -> "a{sv}":
        return {
            "applications": Variant(
                "u", len(self.engine.applications)
            ),
            "files": Variant(
                "u", len(self.engine.files)
            ),
            "total": Variant(
                "u",
                len(self.engine.applications)
                + len(self.engine.files)
            )
        }


async def periodic_refresh(engine):
    while True:
        await asyncio.sleep(REFRESH_INTERVAL)

        try:
            await engine.refresh()

        except Exception:
            log.exception("Failed to refresh index")


async def main():
    engine = SearchEngine()

    await engine.refresh()

    bus = await MessageBus().connect()

    service = SearchService(engine)

    bus.export(OBJECT_PATH, service)
    await bus.request_name(BUS_NAME)

    log.info("sherlock is running")
    log.info("D-Bus service: %s", BUS_NAME)

    refresh_task = asyncio.create_task(
        periodic_refresh(engine)
    )

    try:
        await bus.wait_for_disconnect()

    finally:
        refresh_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        log.info("sherlock stopped")
