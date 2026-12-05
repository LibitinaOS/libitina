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

import os
import sys
import subprocess

# hard-disable webview remote debugging
os.environ["WEBVIEW_REMOTE_DEBUG"] = "0"

# remove any existing qt/chromium debug flags
os.environ.pop("QTWEBENGINE_REMOTE_DEBUGGING", None)

flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
flags = " ".join(
    f for f in flags.split()
    if not f.startswith("--remote-debugging-port")
)

if flags:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = flags
else:
    os.environ.pop("QTWEBENGINE_CHROMIUM_FLAGS", None)

# launch main.py using the same python executable
subprocess.run([sys.executable, "main.py"], check=True)
