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
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import user_display
import velocity


class DisplayNameTests(unittest.TestCase):
    def test_velocity_display_name(self):
        definitions = Path(__file__).resolve().parents[2] / "Velocity" / "VelocityFlags.json"
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(velocity, "FLAGS_PATH", definitions), \
             patch.object(velocity, "CONF_PATH", Path(directory) / "config.json"), \
             patch.object(user_display.pwd, "getpwnam") as lookup:
            self.assertEqual(user_display.display_name("alex"), "alex")
            lookup.assert_not_called()

            velocity._update_overrides("yui_show_fullname", "enabled")
            lookup.return_value.pw_gecos = " Alex García ,Office,555-1234"
            self.assertEqual(user_display.display_name("alex"), "Alex García")
            lookup.return_value.pw_gecos = " ,Office,555-1234"
            self.assertEqual(user_display.display_name("alex"), "alex")
            lookup.side_effect = KeyError
            self.assertEqual(user_display.display_name("alex"), "alex")
