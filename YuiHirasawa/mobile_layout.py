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

"""Shared mobile safe-area layout in compositor logical pixels."""

from settings import load_config


def load_layout():
    return load_config()["mobile_layout"]


def inset_content(widget, layout, *, top=0, bottom=0, left=0, right=0):
    """Inset content while leaving its window background edge-to-edge."""
    widget.set_margin_top(layout["safe_inset_top"] + top)
    widget.set_margin_bottom(layout["safe_inset_bottom"] + bottom)
    widget.set_margin_start(layout["safe_inset_left"] + left)
    widget.set_margin_end(layout["safe_inset_right"] + right)
