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

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tv_screensaver as saver


class ScreenSaverTests(unittest.TestCase):
    def test_idle_bindings_without_packaged_extension(self):
        with patch.dict(sys.modules, {"pywayland.protocol.ext_idle_notify_v1": None}):
            notifier = saver._idle_notifier()
        self.assertEqual(notifier.name, "ext_idle_notifier_v1")
        self.assertTrue(hasattr(notifier.proxy_class, "get_idle_notification"))

    def test_media(self):
        for status, metadata, expected in (
            ("Paused", {"xesam:url": "file:///film.mp4"}, False),
            ("Stopped", {"xesam:contentType": "video/mp4"}, False),
            ("Playing", {"xesam:url": "https://host/a.MKV?t=2"}, True),
            ("Playing", {"xesam:contentType": "video/mp4"}, True),
            ("Playing", {"xesam:url": "file:///song.mp3"}, False),
            ("Playing", {"xesam:contentType": "audio/webm", "xesam:url": "file:///song.webm"}, False),
            ("Playing", {"xesam:title": "Bluetooth Audio"}, False),
        ):
            with self.subTest(status=status, metadata=metadata):
                self.assertEqual(saver.playing_video({"PlaybackStatus": status, "Metadata": metadata}), expected)

    def test_checks_multiple_players(self):
        names = [saver.MPRIS_PREFIX + player for player in ("music", "movies")]
        with patch.object(saver, "_session_call", side_effect=[
            (names,), ({"PlaybackStatus": "Playing"},),
            ({"PlaybackStatus": "Playing", "Metadata": {"xesam:url": "file:///movie.mp4"}},)
        ]):
            self.assertTrue(saver.inhibited())

    def test_bounce_reflects_at_edges(self):
        self.assertEqual([saver.bounce(t, 100) for t in (0, 80, 100, 120, 200, 300)],
                         [0, 80, 100, 80, 0, 100])
        self.assertEqual(saver.bounce(10, 0), 0)

    def setUp(self):
        with patch.object(saver.ScreenSaver, "_connect_idle"), patch.object(saver.Gio, "bus_own_name", return_value=0):
            self.monitor = saver.ScreenSaver()
        self.addCleanup(self.monitor.close)
        self.monitor.set_locked(False)

    @patch.object(saver, "SaverWindow")
    def test_idle_resume_and_late_query(self, window):
        self.assertEqual(saver.IDLE_MS, 120_000)
        with patch.object(self.monitor, "_check"):
            self.monitor._idled()
        self.monitor._update(True)
        window.assert_not_called()
        self.monitor._update(False)
        window.return_value.show_all.assert_called_once()
        self.assertTrue(self.monitor.dismiss())
        window.return_value.destroy.assert_called_once()
        self.monitor._update(False)
        window.assert_called_once()
        self.assertFalse(self.monitor.timer)

    @patch.object(saver, "SaverWindow")
    def test_inhibition_and_lock(self, window):
        self.monitor.idle = True
        self.monitor._method(None, ":1.2", None, None, "Inhibit", None, Mock())
        self.monitor._update(False)
        window.assert_not_called()
        self.monitor._changed(None, None, None, None, None, saver.GLib.Variant("(sss)", (":1.2", ":1.2", "")))
        self.monitor._update(False)
        window.assert_called_once()
        self.monitor.set_locked(True)
        window.return_value.destroy.assert_called_once()
