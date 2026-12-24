# SPDX-License-Identifier: GPL-3.0-or-later
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import velocity
from yui_i18n import translator


class LocalizationTests(unittest.TestCase):
    @patch.dict(os.environ, LANG="ja_JP.UTF-8", LC_ALL="C.UTF-8", LANGUAGE="en")
    def test_lang_selects_component_catalog(self):
        self.assertEqual(translator("yuihirasawa")("Launch"), "起動")
        settings = translator("yuisettings")
        self.assertEqual(settings("Settings"), "設定")
        self.assertEqual(settings("Launch"), "Launch")
        self.assertEqual(translator("unknown")("Settings"), "Settings")

    @patch.dict(os.environ)
    @patch("yui_i18n.get_choice", return_value="disabled")
    def test_wireless_terminology(self, _choice):
        for lang in ("ja_JP.UTF-8", "zh_CN", "ko", "th_TH", "hi_IN", "ru_KZ"):
            os.environ["LANG"] = lang
            for component in ("yuisettings", "yuihirasawa"):
                self.assertEqual(translator(component)("Wi-Fi"), "WLAN")
        for lang in ("en_US", "en_SG", "de_DE", "C", ""):
            os.environ["LANG"] = lang
            self.assertEqual(translator("yuisettings")("Wi-Fi"), "Wi-Fi")

    @patch.dict(os.environ, LANG="en_US.UTF-8")
    def test_systemwide_wlan_override(self):
        definitions = Path(__file__).resolve().parents[2] / "Velocity/VelocityFlags.json"
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(velocity, "FLAGS_PATH", definitions), \
                patch.object(velocity, "CONF_PATH", Path(directory) / "config.json"):
            self.assertEqual(velocity.get_choice("use_generic_wlan"), "disabled")
            self.assertEqual(translator("yuisettings")("Wi-Fi password"), "Wi-Fi password")
            velocity._update_overrides("use_generic_wlan", "enabled")
            for lang in ("en_US", "de_DE", "C", "ja_JP.UTF-8"):
                os.environ["LANG"] = lang
                for component in ("yuisettings", "yuihirasawa"):
                    self.assertEqual(translator(component)("Wi-Fi"), "WLAN")
            os.environ["LANG"] = "en_US"
            self.assertEqual(translator("yuihirasawa")("Wi-Fi off"), "WLAN off")
            self.assertEqual(translator("yuisettings")("Wi-Fi password"), "WLAN password")
            velocity._update_overrides("use_generic_wlan", "default")
            self.assertEqual(translator("yuihirasawa")("Wi-Fi"), "Wi-Fi")

    @patch.dict(os.environ, clear=True)
    def test_english_fallback(self):
        self.assertEqual(translator("yuisettings")("Settings"), "Settings")
        for lang in ("en_US.UTF-8", "fr_FR", "C.UTF-8", "POSIX", "", "../ja"):
            with self.subTest(lang=lang):
                os.environ["LANG"] = lang
                self.assertEqual(translator("yuisettings")("Settings"), "Settings")
