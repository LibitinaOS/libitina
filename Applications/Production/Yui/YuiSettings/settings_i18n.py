# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared translation function for Settings pages."""

from pathlib import Path
import sys

# Installed applications bundle the loader alongside this file.
if not Path(__file__).with_name("yui_i18n.py").is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "YuiHirasawa"))

from yui_i18n import translator

tr = translator("yuisettings")
