"""Run with python3 -m unittest discover -s Control/CEC."""

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("cec", Path(__file__).with_name("main.py"))
cec = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cec)


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        with patch.object(cec, "ctl", return_value="Logical Address Mask : 0x0000"), \
                patch("builtins.open"), patch.object(cec.os, "set_blocking"), \
                patch.object(cec.fcntl, "ioctl"):
            self.player = cec.Playback("/dev/cec0", 0x1000)

    @patch.object(cec, "ctl")
    def test_wake_and_remote_activation(self, ctl):
        self.player.key_pressed(12)
        self.player.key_pressed(13)
        self.assertEqual(ctl.call_count, 2)
        ctl.assert_any_call("/dev/cec0", "-s", "-t0", "--image-view-on",
                            "--active-source", "phys-addr=1.0.0.0")
        ctl.assert_any_call("/dev/cec0", "-s", "-t0", "--menu-status", "menu-state=activated")

    def test_switching_away_cancels_retry(self):
        self.player.announce = Mock()
        self.player.key_pressed(10)
        self.player.handle(bytes.fromhex("0f 80 10 00 20 00"))
        self.assertIsNone(self.player.retry)
        self.player.handle(bytes.fromhex("0f 85"))
        self.player.announce.assert_called_once_with(wake=True)

    def test_tv_selects_pi(self):
        self.player.announce = Mock()
        self.player.handle(bytes.fromhex("0f 86 10 00"))
        self.player.announce.assert_called_once_with()

    def test_remote_map(self):
        self.assertEqual(cec.KEYMAP[0], 28)
        self.assertEqual(cec.KEYMAP[0x0D], 1)
        self.assertEqual(cec.KEYMAP[0x2C], 125)

    def test_digits_and_colors(self):
        self.assertEqual([cec.KEYMAP[i] for i in range(0x20, 0x2a)], [11, *range(2, 11)])
        self.assertEqual([cec.KEYMAP[i] for i in range(0x71, 0x75)], [59, 60, 61, 62])

    @patch.object(cec.fcntl, "ioctl")
    def test_select_follows_real_release(self, ioctl):
        device = Mock()
        self.player.select_hold = cec.SelectHold(device)
        self.player.handle(bytes.fromhex("04 44 00"))
        self.player.handle(bytes.fromhex("04 44 00"))
        device.write.assert_called_once_with(1, 28, 1)
        self.player.handle(bytes.fromhex("04 45"))
        device.write.assert_called_with(1, 28, 0)
        self.assertEqual(device.write.call_count, 2)
        self.assertIsNone(self.player.select_hold.deadline)

    @patch.object(cec.fcntl, "ioctl")
    def test_shutdown_releases_select(self, ioctl):
        device = Mock()
        self.player.select_hold = cec.SelectHold(device)
        self.player.handle(bytes.fromhex("04 44 00"))
        self.player.select_hold.close()
        device.write.assert_called_with(1, 28, 0)
        device.close.assert_called_once()
