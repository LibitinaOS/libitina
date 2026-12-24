# Yui Settings - system settings for the Yui shell.
# Copyright (C) 2026 Pixel Prowler
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only viewers for bundled notices and Linux package copyright files."""

import gzip
import zlib
from functools import partial
from pathlib import Path

from gi.repository import Gtk

from settings_i18n import tr
from service_page import action_row, group, label, present_dialog


APP_DIR = Path(__file__).resolve().parent
PACKAGE_DOCS = Path("/usr/share/doc")
DOCUMENTS = (
    ("LibitinaOS", "GNU General Public License v3 or later", "LICENSE"),
    ("nws-ez", "MIT License", "OpenWidgets/nws-ez/LICENSE"),
    ("Inclusive Sans", "SIL Open Font License, Version 1.1", "Fonts/InclusiveSans/OPL.txt"),
    (tr("Default wallpapers"), tr("Image credits and licenses"),
     "YuiHirasawa/assets/icons/backgrounds/README.md"),
)


def add_legal_section(page):
    legal = group(page.body, tr("Legal"))
    documents = APP_DIR / "legal"
    if APP_DIR.parts[-4:] == ("Applications", "Production", "Yui", "YuiSettings"):
        documents = APP_DIR.parents[3]
    for title, subtitle, filename in DOCUMENTS:
        action_row(legal, title, subtitle,
                   callback=partial(show_document, page, title, documents / filename))
    action_row(legal, tr("Linux package copyright"), tr("Browse installed package notices"),
               callback=partial(show_package_copyright, page))


def show_document(parent, title, path):
    try:
        if not path.is_file():
            raise FileNotFoundError(f"{path} is unavailable.")
        if path.suffix == ".gz":
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as source:
                text = source.read()
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
    except (OSError, EOFError, zlib.error) as exc:
        notice = label(f"Could not read the document.\n{exc}")
        notice.set_margin_start(12)
        notice.set_margin_end(12)
        notice.set_margin_top(12)
        present_dialog(parent, title, notice)
        return

    viewer = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                          left_margin=12, right_margin=12, top_margin=12, bottom_margin=12)
    buffer = viewer.get_buffer()
    buffer.set_text(text.replace("\0", "\ufffd"))
    buffer.place_cursor(buffer.get_start_iter())
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.add(viewer)
    present_dialog(parent, title, scroll, width=660)


def show_package_copyright(parent):
    explorer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
    search = Gtk.SearchEntry(placeholder_text=tr("Search packages"), width_chars=12)
    search.get_accessible().set_name(tr("Search packages"))
    explorer.pack_start(search, False, False, 0)

    packages = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.add(packages)
    explorer.pack_start(scroll, True, True, 0)

    empty_message = tr("No package copyright files were found.")
    try:
        directories = sorted(PACKAGE_DOCS.iterdir(), key=lambda path: path.name.casefold())
        for directory in directories:
            for filename in ("copyright", "copyright.gz"):
                path = directory / filename
                if path.is_file():
                    action_row(packages, directory.name,
                               callback=partial(show_document, explorer, directory.name, path))
                    break
    except OSError:
        empty_message = f"Could not browse {PACKAGE_DOCS}."
    if packages.get_children():
        empty_message = tr("No matching packages.")
    else:
        search.set_sensitive(False)
    packages.set_placeholder(label(empty_message))
    packages.set_filter_func(
        lambda row: search.get_text().strip().casefold() in row.get_title().casefold()
    )
    search.connect("search-changed", lambda *_: packages.invalidate_filter())
    present_dialog(parent, tr("Linux package copyright"), explorer)
