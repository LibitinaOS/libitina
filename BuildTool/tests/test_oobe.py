# LibitinaOS BuildTool - operating system image build tools.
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

"""Check recovery boot ordering and the temporary account's shutdown permission."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_cleanup import builder


class OobeTests(unittest.TestCase):
    def test_recovery_installed_before_lightdm_and_enabled(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(builder, 'run') as run:
            root = Path(directory)
            builder.configure_oobe(root)
            service = (root / 'etc/systemd/system/libitina-oobe-recovery.service').read_text()
            self.assertIn('Before=lightdm.service\n', service)
            self.assertIn('ConditionPathExists=/var/lib/libitina-setup-in-progress\n', service)
            self.assertIn('ConditionPathExists=!/var/lib/libitina/setup-complete\n', service)
            self.assertIn('ExecStart=/usr/bin/python3 /usr/share/libitina/Belle/provision.py --recover-oobe\n', service)
            run.assert_any_call('chroot', root, 'systemctl', 'enable', 'libitina-oobe-recovery.service')
            sudoers = root / 'etc/sudoers.d/libitina-oobe'
            self.assertIn('/usr/bin/systemctl poweroff\n', sudoers.read_text())
            self.assertEqual(sudoers.stat().st_mode & 0o777, 0o440)


if __name__ == '__main__':
    unittest.main()
