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

"""Account names for the desktop launcher and lock screen."""

import pwd

from velocity import get_choice


def display_name(username: str) -> str:
    if get_choice("yui_show_fullname") != "enabled":
        return username
    try:
        # Only the first GECOS field is the name. Later fields may contain phone numbers.
        name = pwd.getpwnam(username).pw_gecos.partition(",")[0].strip()
    except (KeyError, OSError):
        return username
    return name or username
