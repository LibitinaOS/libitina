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

"""Verify temporary mobile configuration and session cleanup without a compositor."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labwc_session


class SessionTests(unittest.TestCase):
    def check_session(self, shell, bus="", font_installed=True):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            user = base / "user"
            system = base / "system"
            for directory in (user, system):
                (directory / "labwc").mkdir(parents=True)
            original = b'<labwc_config><theme><name>My theme</name></theme><windowRules><windowRule identifier="special" serverDecoration="yes" /></windowRules></labwc_config>'
            source = user / "labwc" / "rc.xml"
            source.write_bytes(original)
            (system / "labwc" / "rc.xml").write_text('<labwc_config><core><gap>4</gap></core></labwc_config>')
            paths = []

            def run(command, env):
                overlay = Path(env["XDG_CONFIG_DIRS"].split(":")[0])
                paths.append(overlay)
                config = overlay / "labwc" / "rc.xml"
                if shell in ("desktop", "mobile"):
                    config = Path(command[command.index("--config") + 1])
                    paths.append(config)
                root = ET.parse(config).getroot()
                shortcut = root.find("keyboard/keybind[@key='W-c']/action")
                self.assertEqual(shortcut.get("name"), "Execute")
                self.assertTrue(shortcut.get("command").endswith(" --control-center"))
                if shell == "mobile":
                    self.assertEqual(root.findtext("theme/name"), "My theme")
                    self.assertEqual(root.findtext("core/gap"), "4")
                    rules = root.findall("windowRules/windowRule")
                    self.assertEqual(rules[0].get("identifier"), "special")
                    self.assertEqual(rules[-2].attrib, {"identifier": "*", "serverDecoration": "no"})
                    self.assertIsNone(rules[-2].find("action"))
                    self.assertEqual(rules[-1].attrib, {"type": "normal"})
                    self.assertEqual(rules[-1].find("action").get("name"), "Maximize")
                elif shell == "desktop":
                    self.assertIsNotNone(root.find("desktops"))
                else:
                    self.assertNotIn("--config", command)
                fonts = ET.parse(config).getroot().findall("theme/font")
                expected = (
                    {
                        "ActiveWindow": "Inclusive Sans",
                        "InactiveWindow": "Inclusive Sans",
                        "MenuHeader": "Inclusive Sans",
                        "MenuItem": "Inclusive Sans",
                        "OnScreenDisplay": "Inclusive Sans",
                    }
                    if font_installed else {}
                )
                self.assertEqual({font.get("place"): font.findtext("name") for font in fonts}, expected)
                self.assertNotIn('DISPLAY', env)
                self.assertNotIn('WAYLAND_DISPLAY', env)
                self.assertEqual(env['XDG_SESSION_TYPE'], 'wayland')
                self.assertEqual(env['GDK_BACKEND'], 'wayland')
                if bus:
                    self.assertEqual(command[0], 'labwc')
                    self.assertEqual(env['DBUS_SESSION_BUS_ADDRESS'], bus)
                else:
                    self.assertEqual(command[:2], ['dbus-run-session', '--'])
                self.assertEqual(source.read_bytes(), original)
                return type("Result", (), {"returncode": 0})()

            families = "Inclusive Sans,Inclusive Sans Light\n" if font_installed else ""
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(user), "XDG_CONFIG_DIRS": str(system), "DISPLAY": ":0", "WAYLAND_DISPLAY": "greeter", "GDK_BACKEND": "x11", "DBUS_SESSION_BUS_ADDRESS": bus}), patch.object(labwc_session, "load_config", return_value={"shell": shell}), patch.object(labwc_session.subprocess, "run", side_effect=run), patch.object(labwc_session.subprocess, "check_output", return_value=families):
                self.assertEqual(labwc_session.main(), 0)
            self.assertEqual(source.read_bytes(), original)
            self.assertTrue(all(not path.exists() for path in paths))

    def test_mobile_copy_preserves_settings_and_is_cleaned_up(self):
        self.check_session("mobile")

    def test_desktop_keeps_existing_config_selection(self):
        self.check_session("desktop")

    def test_existing_session_bus_is_preserved(self):
        self.check_session('desktop', bus='unix:path=/run/user/1000/bus', font_installed=False)

    def test_tv_uses_control_center_shortcut_from_overlay(self):
        self.check_session("tv")

    def test_mobile_without_existing_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            dirs = [Path(temporary)]
            root = ET.fromstring(labwc_session.mobile_xml(dirs, labwc_session.overlay_xml(dirs)))
            self.assertIsNotNone(root.find("keyboard/default"))
            self.assertEqual(root.find("windowRules/windowRule/action").get("name"), "Maximize")


if __name__ == "__main__":
    unittest.main()
