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

"""Launch the configured Yui shell."""

from importlib import import_module
import sys

from settings import load_config


def main() -> int:
    if sys.argv[1:] == ["--show-launcher"]:
        from launcher_control import open_launcher
        return open_launcher()
    if sys.argv[1:] == ["--control-center"]:
        from launcher_control import toggle_control_center
        return toggle_control_center()
    shell = import_module(load_config()["shell"])
    return shell.main()


if __name__ == "__main__":
    raise SystemExit(main())
