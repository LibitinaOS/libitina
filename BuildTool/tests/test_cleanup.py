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

import contextlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('builder', Path(__file__).parents[1] / 'main.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class CleanupTests(unittest.TestCase):
    def test_applications_and_rebranding_run_in_guest_after_yui_installation(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(builder, 'chroot_mounts', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'inhibit_services', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'configure_oobe'), patch.object(builder, 'install_desktop_appearance'), \
                patch.object(builder, 'run') as run:
            root = Path(temp)
            builder.install_guest(root, SimpleNamespace(root_password=None, arch='amd64'), False)
            calls = [call.args for call in run.call_args_list]
            apps = ('chroot', root, '/usr/bin/python3',
                    '/usr/share/libitina/Applications/install.py', '--system')
            branding = ('chroot', root, '/usr/bin/python3',
                        '/usr/share/libitina/DeNura/main.py')
            self.assertEqual(calls.count(apps), 1)
            self.assertEqual(calls.count(branding), 1)
            yui = next(i for i, args in enumerate(calls)
                       if '/usr/share/libitina/YuiHirasawa/install-debian.sh' in args)
            self.assertLess(yui, calls.index(apps))
            self.assertLess(calls.index(apps), calls.index(branding))
            packages = next(args for args in calls if 'apt-get' in args and 'install' in args)
            self.assertIn('desktop-file-utils', packages)
            self.assertTrue({
                'gir1.2-webkit2-4.1', 'gir1.2-gst-plugins-base-1.0', 'gstreamer1.0-gtk3',
                'firmware-iwlwifi', 'bluez', 'bluez-firmware',
            }.issubset(packages))
            for app in ('Forum', 'Resonance'):
                installed = f'/usr/share/libitina/applications/{app}/main.py'
                check = next(i for i, args in enumerate(calls) if installed in args)
                self.assertLess(calls.index(apps), check)

    def test_yui_installer_uses_clean_guest_environment(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(builder, 'chroot_mounts', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'inhibit_services', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'configure_oobe'), patch.object(builder, 'install_desktop_appearance'), \
                patch.object(builder, 'run') as run:
            root = Path(temp)
            builder.install_guest(root, SimpleNamespace(root_password=None, arch='amd64'), False)
            installer_calls = [call.args for call in run.call_args_list
                               if '/usr/share/libitina/YuiHirasawa/install-debian.sh' in call.args]
            self.assertEqual(installer_calls, [(
                'chroot', root, 'env', '-i', 'PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                'HOME=/root', 'USER=root', 'LOGNAME=root', 'LANG=C', 'LC_ALL=C',
                'DEBIAN_FRONTEND=noninteractive', 'bash',
                '/usr/share/libitina/YuiHirasawa/install-debian.sh')])

    def test_bootable_guest_installs_grub_tools_and_checks_them(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(builder, 'chroot_mounts', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'inhibit_services', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'configure_oobe'), patch.object(builder, 'install_desktop_appearance'), \
                patch.object(builder, 'run') as run:
            builder.install_guest(Path(temp), SimpleNamespace(root_password=None, arch='amd64'), True)
            calls = [call.args for call in run.call_args_list]
            installation = next(args for args in calls if 'install' in args and 'apt-get' in args)
            self.assertIn('grub2-common', installation)
            self.assertIn('grub-efi-amd64-bin', installation)
            self.assertIn('libpam-systemd', installation)
            verification = next(args for args in calls if 'verify-guest-commands' in args)
            self.assertIn('grub-install', verification)
            self.assertIn('update-grub', verification)

    def test_splash_hold_is_opt_in_and_ordered_before_the_plymouth_handoff(self):
        for seconds in (0, 3):
            with self.subTest(seconds=seconds), tempfile.TemporaryDirectory() as temp, \
                    patch.object(builder, 'chroot_mounts', return_value=contextlib.nullcontext()), \
                    patch.object(builder, 'inhibit_services', return_value=contextlib.nullcontext()), \
                    patch.object(builder, 'configure_oobe'), \
                    patch.object(builder, 'install_desktop_appearance'), \
                    patch.object(builder, 'run') as run:
                root = Path(temp)
                args = SimpleNamespace(root_password=None, arch='amd64', splash_hold=seconds)
                builder.install_guest(root, args, True)
                name = 'libitina-splash-hold.service'
                unit = root / 'etc/systemd/system' / name
                if not seconds:
                    self.assertFalse(unit.exists())
                    continue
                config = unit.read_text()
                self.assertIn('After=plymouth-start.service\n', config)
                self.assertIn('Before=display-manager.service plymouth-quit.service\n', config)
                self.assertIn('ExecStart=/usr/bin/sleep 3\n', config)
                self.assertIn('WantedBy=plymouth-start.service\n', config)
                run.assert_any_call('chroot', root, 'systemctl', 'enable', name)

    def test_chroot_environment_has_no_host_identity_or_locale(self):
        with patch.dict(os.environ, {'SUDO_USER': 'host-user', 'LANG': 'unavailable.UTF-8',
                                     'LC_ALL': 'unavailable.UTF-8', 'XDG_CONFIG_HOME': '/host/config'}), \
                patch.object(builder.subprocess, 'run') as run:
            builder.run('chroot', '/guest', 'apt-get', 'update')
            environment = run.call_args.kwargs['env']
            self.assertEqual(environment['LC_ALL'], 'C')
            self.assertEqual(environment['LANG'], 'C')
            self.assertEqual(environment['USER'], 'root')
            self.assertNotIn('SUDO_USER', environment)
            self.assertNotIn('XDG_CONFIG_HOME', environment)
            self.assertIn('/usr/sbin', environment['PATH'].split(':'))

    def test_all_unmounts_attempted_preserving_build_error(self):
        with patch.object(builder, 'mounts_under', return_value=[Path('/mounted')]), \
                patch.object(builder, 'run', side_effect=subprocess.CalledProcessError(1, 'umount')) as run:
            with self.assertRaisesRegex(RuntimeError, 'original failure'):
                try:
                    raise RuntimeError('original failure')
                finally:
                    builder.unmount_all(['sys', 'proc', 'dev'])
            self.assertEqual(run.call_count, 3)

    def test_unmount_failure_without_build_error_is_reported(self):
        with patch.object(builder, 'mounts_under', return_value=[Path('/mounted')]), \
                patch.object(builder, 'run', side_effect=subprocess.CalledProcessError(1, 'umount')):
            with self.assertRaises(subprocess.CalledProcessError):
                builder.unmount_all(['dev'])

    def test_already_unmounted_paths_are_skipped(self):
        with patch.object(builder, 'mounts_under', side_effect=[[], [], [Path('/guest/dev')]]), \
                patch.object(builder, 'run') as run:
            builder.unmount_all(['/guest/sys', '/guest/proc', '/guest/dev'])
            run.assert_called_once_with('umount', '-R', '/guest/dev')

    def test_mountinfo_decodes_spaces_and_matches_only_subtree(self):
        with patch.object(Path, 'read_text', return_value=(
                '1 2 3 / /guest\\040root/dev rw - tmpfs tmpfs rw\n'
                '4 2 3 / /guest\\040root-other rw - tmpfs tmpfs rw\n')):
            self.assertEqual(builder.mounts_under('/guest root'), [Path('/guest root/dev')])

    def test_policy_restored_after_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            builder.write(root, '/usr/sbin/policy-rc.d', 'original', 0o750)
            with self.assertRaises(ValueError):
                with builder.inhibit_services(root):
                    self.assertIn('exit 101', (root / 'usr/sbin/policy-rc.d').read_text())
                    raise ValueError()
            policy = root / 'usr/sbin/policy-rc.d'
            self.assertEqual(policy.read_text(), 'original')
            self.assertEqual(policy.stat().st_mode & 0o777, 0o750)

    def test_mounted_directory_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as outer:
            temp = Path(outer).resolve() / 'build'
            temp.mkdir()
            with patch.object(builder.tempfile, 'mkdtemp', return_value=str(temp)), \
                    patch.object(Path, 'read_text', return_value=f'1 2 3 / {temp}/root/dev rw - tmpfs tmpfs rw\n'), \
                    patch.object(builder.shutil, 'rmtree') as remove:
                with builder.build_directory():
                    pass
                remove.assert_not_called()

    def test_tmp_rejected_before_filesystem_probe(self):
        with patch.object(builder, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'Refusing build storage under /tmp'):
                builder.check_build_storage(Path('/tmp/build'))
            run.assert_not_called()

    def test_ram_filesystems_rejected(self):
        for filesystem in ('tmpfs', 'ramfs', ''):
            with self.subTest(filesystem=filesystem), patch.object(
                    builder, 'run', return_value=subprocess.CompletedProcess([], 0, filesystem)):
                with self.assertRaises(RuntimeError):
                    builder.check_build_storage(Path('/var/lib/build'))

    def test_disk_filesystem_accepted(self):
        with patch.object(builder, 'run', return_value=subprocess.CompletedProcess([], 0, 'ext4\n')):
            builder.check_build_storage(Path('/var/lib/build'))

    def test_force_tmp_explicitly_bypasses_restriction(self):
        with patch.object(builder, 'run') as run:
            builder.check_build_storage(Path('/tmp/build'), force_tmp=True)
            run.assert_not_called()

    def test_symlink_into_tmp_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            link = Path(directory) / 'alias'
            link.symlink_to('/tmp', target_is_directory=True)
            with self.assertRaises(RuntimeError):
                builder.check_build_storage(link)

    def test_dev_bind_is_made_slave_and_all_mounts_removed(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(builder, 'mounts_under', return_value=[Path('/mounted')]), \
                patch.object(builder, 'run') as run:
            root = Path(temp)
            with builder.chroot_mounts(root):
                pass
            calls = [call.args for call in run.call_args_list]
            self.assertIn(('mount', '--make-rslave', root / 'dev'), calls)
            self.assertEqual(calls[-3:], [('umount', '-R', root / name) for name in ('sys', 'proc', 'dev')])


if __name__ == '__main__':
    unittest.main()
