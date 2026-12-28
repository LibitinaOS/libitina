# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-user counts for apps opened from the desktop launcher."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3


def _database_path():
    state_dir = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return state_dir / "yui" / "launcher-usage.sqlite3"


def launch_counts():
    path = _database_path()
    if not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            return dict(db.execute("SELECT app_id, launches FROM app_usage"))
    except (OSError, sqlite3.Error, ValueError):
        return {}


def record_launch(app_id):
    if not app_id:
        return
    path = _database_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.1)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS app_usage "
                       "(app_id TEXT PRIMARY KEY, launches INTEGER NOT NULL)")
            db.execute("INSERT INTO app_usage VALUES (?, 1) "
                       "ON CONFLICT(app_id) DO UPDATE SET launches = launches + 1",
                       (app_id,))
    except (OSError, sqlite3.Error):
        # Usage history is optional and must not interfere with launching apps.
        pass
