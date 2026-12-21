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
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_cleanup import builder


class ArchitectureTests(unittest.TestCase):
    def test_build_metadata_records_build_options(self):
        for variant, debug, status in [('normal', False, ''), ('holo', True, ' M file\n'),
                                       ('recovery', True, '?? new-file\n')]:
            github_actions = variant == 'holo'
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temp, \
                    patch.dict(builder.os.environ, {'GITHUB_ACTIONS': str(github_actions).lower()}), \
                    patch.object(builder, 'run', side_effect=[
                        SimpleNamespace(stdout='commit\n'), SimpleNamespace(stdout='branch\n'),
                        SimpleNamespace(stdout=status)]):
                root = Path(temp)
                command = ['python3', 'BuildTool/main.py', 'img', 'output image.img']
                args = SimpleNamespace(arch='amd64', debug=debug, build_cmdline=command,
                                       rootless=variant == 'holo', recovery=variant != 'normal')
                builder.install_build_metadata(root, args, variant)
                metadata = json.loads((root / 'etc/libitina-info').read_text())
                self.assertEqual(metadata['build_cmdline'], command)
                self.assertIs(metadata['is_github_actions'], github_actions)
                self.assertIs(metadata['is_rootless'], args.rootless)
                self.assertIs(metadata['has_recovery'], args.recovery)
                self.assertEqual(metadata['variant'], variant)
                self.assertIs(metadata['is_debug'], debug)
                self.assertIs(metadata['is_dirty'], bool(status))

    def test_build_cmdline_preserves_arguments_and_redacts_password(self):
        for password_args, redacted in [
                (['--root-password', 'fake password'], ['--root-password', '<redacted>']),
                (['--root-p=fake password'], ['--root-p=<redacted>'])]:
            argv = ['BuildTool/main.py', '--_mount-namespace', 'img', 'output image.img',
                    '--rootless', '--recovery', *password_args]
            python_args = ['python3', '-B']
            with patch.object(builder.sys, 'argv', argv), \
                    patch.object(builder.sys, 'orig_argv', python_args + argv):
                self.assertEqual(builder.build_cmdline(),
                                 [*python_args, argv[0], *argv[2:6], *redacted])

    def test_debug_ssh_authentication_respects_explicit_root_password(self):
        for debug, supplied, expected in [(False, None, None), (False, 'custom', 'custom'),
                                          (True, None, 'debug'), (True, 'custom', 'custom')]:
            with self.subTest(debug=debug, supplied=supplied), \
                    tempfile.TemporaryDirectory() as temp, patch.object(builder, 'run') as run:
                root = Path(temp)
                builder.configure_guest_authentication(
                    root, SimpleNamespace(debug=debug, root_password=supplied))
                sshd = root / 'etc/ssh/sshd_config.d/00-libitina-debug.conf'
                if debug:
                    self.assertEqual(sshd.read_text(),
                                     'PasswordAuthentication yes\nPermitRootLogin yes\n')
                else:
                    self.assertFalse(sshd.exists())
                if expected is None:
                    run.assert_not_called()
                else:
                    run.assert_called_once_with('chroot', root, 'chpasswd',
                                                input=f'root:{expected}\n')

    def test_native_and_cross_detection(self):
        for host, native, foreign in [('x86_64', 'amd64', 'arm64'), ('aarch64', 'arm64', 'amd64')]:
            with patch.object(builder.platform, 'machine', return_value=host):
                self.assertFalse(builder.cross_build(native))
                self.assertTrue(builder.cross_build(foreign))

    def test_native_build_does_not_require_qemu(self):
        with patch.object(builder, 'cross_build', return_value=False), patch.object(Path, 'read_text') as read:
            builder.require_cross_emulation('arm64')
            read.assert_not_called()

    def test_cross_build_requires_enabled_fixed_interpreter(self):
        for registration, global_status, accepted in [
                ('enabled\nflags: POCF\n', 'enabled', True),
                ('enabled\nflags: POC\n', 'enabled', False),
                ('disabled\nflags: F\n', 'enabled', False),
                ('enabled\nflags: F\n', 'disabled', False)]:
            with self.subTest(registration=registration, global_status=global_status), \
                    patch.object(builder, 'cross_build', return_value=True), \
                    patch.object(Path, 'read_text', side_effect=[registration, global_status]):
                if accepted:
                    builder.require_cross_emulation('arm64')
                else:
                    with self.assertRaisesRegex(RuntimeError, 'F flag'):
                        builder.require_cross_emulation('arm64')

    def test_foreign_bootstrap_uses_two_stages(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(builder, 'cross_build', return_value=True), \
                patch.object(builder, 'chroot_mounts', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'inhibit_services', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'install_libitina'), \
                patch.object(builder, 'run', return_value=SimpleNamespace(stdout='test\n')) as run:
            root = Path(temp)
            args = SimpleNamespace(arch='arm64', release='trixie', mirror='http://example.test',
                                   output=root / 'output.tar.gz', hostname='guest',
                                   build_cmdline=[], rootless=False, recovery=False)
            builder.bootstrap(root, args)
            calls = [call.args for call in run.call_args_list]
            first = next(call for call in calls if call[0] == 'debootstrap')
            self.assertIn('--arch=arm64', first)
            self.assertIn('--foreign', first)
            probe = ('chroot', root, '/bin/true')
            second = ('chroot', root, '/debootstrap/debootstrap', '--second-stage')
            self.assertLess(calls.index(first), calls.index(probe))
            self.assertLess(calls.index(probe), calls.index(second))

    def test_arm64_packages(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(builder, 'chroot_mounts', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'inhibit_services', return_value=contextlib.nullcontext()), \
                patch.object(builder, 'configure_oobe'), patch.object(builder, 'install_desktop_appearance'), \
                patch.object(builder, 'run') as run:
            builder.install_guest(Path(temp), SimpleNamespace(arch='arm64', root_password=None), True)
            packages = next(call.args for call in run.call_args_list if 'install' in call.args)
            self.assertIn('linux-image-arm64', packages)
            self.assertIn('grub-efi-arm64-bin', packages)
            self.assertIn('grub2-common', packages)
            self.assertIn('plymouth', packages)
            self.assertIn('plymouth-themes', packages)
            self.assertNotIn('linux-image-amd64', packages)

    def test_boot_setup_configures_plymouth_and_uses_target_architecture(self):
        for arch, target, filename, kernel_args in [
                ('amd64', 'x86_64-efi', 'BOOTX64.EFI', 'quiet splash'),
                ('arm64', 'arm64-efi', 'BOOTAA64.EFI',
                 'quiet splash plymouth.ignore-serial-consoles')]:
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as temp, \
                    patch.object(builder, 'chroot_mounts', return_value=contextlib.nullcontext()), \
                    patch.object(builder, 'run') as run:
                root = Path(temp)
                loader = root / 'boot/efi/EFI/BOOT' / filename
                loader.parent.mkdir(parents=True)
                loader.touch()
                builder.install_bootloader(root, arch)
                self.assertEqual([call.args for call in run.call_args_list], [
                    ('chroot', root, 'install', '-m', '0644',
                     '/usr/share/libitina/BuildTool/assets/watermark.png',
                     '/usr/share/plymouth/themes/spinner/watermark.png'),
                    ('chroot', root, 'plymouth-set-default-theme', 'bgrt'),
                    ('chroot', root, 'update-initramfs', '-u', '-k', 'all'),
                    ('chroot', root, 'grub-install', f'--target={target}',
                     '--efi-directory=/boot/efi', '--boot-directory=/boot',
                     '--removable', '--no-nvram'),
                    ('chroot', root, 'update-grub'),
                ])
                config = (root / 'etc/default/grub.d/90-libitina.cfg').read_text()
                self.assertIn(f'GRUB_CMDLINE_LINUX_DEFAULT="{kernel_args}"\n', config)

    @unittest.skipUnless(shutil.which('grub-script-check'), 'requires grub-script-check')
    def test_recovery_menu_uses_valid_grub_syntax(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(builder, 'run') as run:
            root = Path(temp) / 'root'
            (root / 'boot').mkdir(parents=True)
            artifacts = Path(temp) / 'recovery'
            artifacts.mkdir()
            for name in ('vmlinuz', 'initrd.img', 'recovery.squashfs'):
                (artifacts / name).touch()
            run.return_value = SimpleNamespace(stdout='1234-5678\n')
            builder.install_recovery(root, artifacts, 'recovery', 'system', 'efi')

            config = subprocess.check_output(['sh', root / 'etc/grub.d/41_recovery'], text=True)
            subprocess.run(['grub-script-check'], input=config, text=True, check=True)


if __name__ == '__main__':
    unittest.main()
