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

"""Exercise persistence shared by the shell and standalone Settings payload."""

from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import settings


class AppSettingsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "yui" / "config.json"
        config_patch = patch.object(settings, "CONFIG_PATH", self.path)
        config_patch.start()
        self.addCleanup(config_patch.stop)

    def test_nana_wordmark(self):
        config = settings.load_config()
        self.assertEqual(config["nana_wordmark"], "libitina")
        config.update(nana_wordmark="custom_medium", nana_custom_text="テレビ")
        settings.save_config(config)
        loaded = settings.load_config()
        self.assertEqual(loaded["nana_wordmark"], "custom_medium")
        self.assertEqual(loaded["nana_custom_text"], "テレビ")
        config.update(nana_wordmark="unknown", nana_custom_text=42)
        with self.assertRaises(ValueError):
            settings.save_config(config)
        self.path.write_text(json.dumps(config))
        self.assertEqual(settings.load_config()["nana_wordmark"], "libitina")
        self.assertEqual(settings.load_config()["nana_custom_text"], "")

    def test_nana_banners_only(self):
        config = settings.load_config()
        self.assertFalse(config["nana_banners_only"])
        config["nana_banners_only"] = True
        settings.save_config(config)
        self.assertTrue(settings.load_config()["nana_banners_only"])
        config["nana_banners_only"] = "false"
        with self.assertRaises(ValueError):
            settings.save_config(config)
        self.path.write_text(json.dumps(config))
        self.assertFalse(settings.load_config()["nana_banners_only"])

    def test_squeekboard_default_validation_and_round_trip(self):
        self.assertFalse(settings.load_config()["squeekboard_enabled"])
        config = settings.load_config()
        config["squeekboard_enabled"] = True
        settings.save_config(config)
        self.assertTrue(settings.load_config()["squeekboard_enabled"])
        saved = self.path.read_bytes()
        for invalid in ("true", 1, None, []):
            config["squeekboard_enabled"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                settings.save_config(config)
            self.assertEqual(self.path.read_bytes(), saved)
            self.path.write_text(json.dumps(config))
            self.assertFalse(settings.load_config()["squeekboard_enabled"])
            self.path.write_bytes(saved)

    def test_defaults_create_empty_list(self):
        config = settings.load_config()
        self.assertEqual(config["software_rendering_apps"], [])
        self.assertEqual(json.loads(self.path.read_text()), config)

    def test_clock_seconds_require_saved_preference_and_shell_flag(self):
        now = datetime(2026, 1, 1, 13, 5, 9)
        self.assertFalse(settings.load_config()["clock_show_seconds"])
        with patch("velocity.get_choice", return_value="enabled") as choice:
            self.assertEqual(settings.system_clock_time(now), "13:05")
            settings.set_clock_show_seconds(True)
            self.assertEqual(settings.system_clock_time(now), "13:05:09")
            choice.assert_called_once_with("yui_enable_timedate_seconds")
            settings.set_clock_format("12h")
            period = now.strftime("%p") or "PM"
            self.assertEqual(settings.system_clock_time(now), f"1:05:09 {period}")
            choice.return_value = "disabled"
            self.assertEqual(settings.system_clock_time(now), f"1:05 {period}")
            self.assertTrue(settings.load_config()["clock_show_seconds"])

    def test_clock_seconds_reject_non_boolean(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"clock_show_seconds": "false"}))
        self.assertFalse(settings.load_config()["clock_show_seconds"])
        with self.assertRaises(ValueError):
            settings.set_clock_show_seconds(1)

    def test_clock_format_defaults_and_round_trips(self):
        self.assertEqual(settings.load_config()["clock_format"], "24h")
        self.path.write_text(json.dumps({"shell": "mobile"}))
        self.assertEqual(settings.load_config()["clock_format"], "24h")
        settings.set_clock_format("12h")
        self.assertEqual(settings.load_config()["clock_format"], "12h")
        self.assertEqual(settings.load_config()["shell"], "mobile")
        saved = self.path.read_bytes()
        with self.assertRaises(ValueError):
            settings.set_clock_format("invalid")
        self.assertEqual(self.path.read_bytes(), saved)
        self.path.write_text(json.dumps({"clock_format": []}))
        self.assertEqual(settings.load_config()["clock_format"], "24h")

    def test_clock_format_at_midnight_noon_and_afternoon(self):
        for hour, twelve_hour, period in ((0, 12, "AM"), (12, 12, "PM"), (15, 3, "PM")):
            with self.subTest(hour=hour):
                now = datetime(2026, 1, 1, hour, 5)
                self.assertEqual(settings.format_clock_time(now, "24h"), f"{hour:02d}:05")
                self.assertEqual(settings.format_clock_time(now, "12h"),
                                 f"{twelve_hour}:05 {now.strftime('%p') or period}")

    def test_existing_config_migrates_and_preserves_other_settings(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({"wallpaper_enabled": False, "shell": "mobile", "future": 42}))
        self.assertEqual(settings.load_config()["software_rendering_apps"], [])
        settings.set_software_rendering_apps(["org.example.App.desktop", "org.example.App.desktop"])
        settings.set_wallpaper_enabled(True)
        settings.set_shell("desktop")
        config = json.loads(self.path.read_text())
        self.assertEqual(config["software_rendering_apps"], ["org.example.App.desktop"])
        self.assertEqual(config["future"], 42)
        self.assertTrue(config["wallpaper_enabled"])
        self.assertEqual(config["shell"], "desktop")
        settings.set_software_rendering_apps([])
        self.assertEqual(settings.load_config()["software_rendering_apps"], [])

    def test_wallpaper_selection_preserves_settings(self):
        settings.set_shell("mobile")
        settings.set_wallpaper_enabled(False)
        for value, filename in (("zohran", "zohran.png"), ("shibuya", "shibuya.jpg"),
                                ("/tmp/custom image.png", "custom image.png")):
            settings.set_wallpaper(value)
            config = settings.load_config()
            self.assertEqual(config["wallpaper"], value)
            self.assertEqual(settings.wallpaper_path(config).name, filename)
            self.assertFalse(config["wallpaper_enabled"])
            self.assertEqual(config["shell"], "mobile")

    def test_invalid_wallpaper_does_not_overwrite_config(self):
        settings.set_wallpaper("shibuya")
        saved = self.path.read_bytes()
        for value in (None, 42, "", "relative/image.png", []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                settings.set_wallpaper(value)
            self.assertEqual(self.path.read_bytes(), saved)

    def test_lock_wallpaper_is_independent_and_round_trips(self):
        settings.set_wallpaper("shibuya")
        settings.set_wallpaper_enabled(False)
        for value in ("zohran", "shibuya", "/tmp/custom lock.png"):
            settings.set_wallpaper(value, lock_screen=True)
            config = settings.load_config()
            self.assertEqual(config["lock_wallpaper"], value)
            self.assertEqual(settings.wallpaper_path(config, key="lock_wallpaper"),
                             settings.wallpaper_path({"wallpaper": value}))
            self.assertEqual(config["wallpaper"], "shibuya")
            self.assertFalse(config["wallpaper_enabled"])
        saved = self.path.read_bytes()
        for invalid in (None, [], "relative.png"):
            with self.assertRaises(ValueError):
                settings.set_wallpaper(invalid, lock_screen=True)
            self.assertEqual(self.path.read_bytes(), saved)

    def test_old_and_invalid_lock_wallpaper_configs_use_default(self):
        self.path.parent.mkdir()
        for data in ({}, {"lock_wallpaper": []}, {"lock_wallpaper": "relative.png"}):
            self.path.write_text(json.dumps(data))
            self.assertEqual(settings.load_config()["lock_wallpaper"], "zohran")

    def test_old_and_malformed_wallpaper_configs_use_default(self):
        self.path.parent.mkdir()
        for data in ({}, {"wallpaper": []}, {"wallpaper": "relative.png"}):
            self.path.write_text(json.dumps(data))
            self.assertEqual(settings.load_config()["wallpaper"], "zohran")

    def test_invalid_ids_leave_saved_config_untouched(self):
        settings.set_software_rendering_apps(["valid.desktop"])
        saved = self.path.read_bytes()
        for invalid in ("valid.desktop", [None], [""], [".desktop"], ["App"],
                        ["/tmp/app.desktop"], ["two words.desktop"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                settings.set_software_rendering_apps(invalid)
            self.assertEqual(self.path.read_bytes(), saved)

    def test_malformed_list_does_not_prevent_shell_startup(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({"shell": "mobile", "software_rendering_apps": 12}))
        config = settings.load_config()
        self.assertEqual(config["software_rendering_apps"], [])
        self.assertEqual(config["shell"], "mobile")

    def test_write_failure_keeps_previous_configuration(self):
        settings.set_software_rendering_apps(["valid.desktop"])
        saved = self.path.read_bytes()
        with patch.object(Path, "replace", side_effect=OSError("read only")):
            with self.assertRaises(OSError):
                settings.set_software_rendering_apps([])
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
