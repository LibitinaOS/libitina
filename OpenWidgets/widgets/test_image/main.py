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

def get_widget():
    return {
        "html": """
<img src=\"/static/downside.png\" alt=\"Test Image\" style=\"max-width: 100%; height: auto; border-radius: var(--card-radius);\" />
""".strip(),
        "css": """"".strip(),
        "js": """"".strip(),
    }
