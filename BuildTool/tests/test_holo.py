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

"""Exercise Holo build selection, client staging, and compositor fallback."""
from contextlib import nullcontext
import hashlib
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_cleanup import builder


class HoloTests(unittest.TestCase):
    def test_guest_selects_holo_setup_and_backports(self):
        for arch in ('amd64', 'arm64'):
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as directory, \
                    patch.object(builder, 'chroot_mounts', return_value=nullcontext()), \
                    patch.object(builder, 'inhibit_services', return_value=nullcontext()), \
                    patch.object(builder, 'install_desktop_appearance'), \
                    patch.object(builder, 'configure_oobe') as oobe, \
                    patch.object(builder, 'configure_holo') as holo, \
                    patch.object(builder, 'run') as run:
                root = Path(directory)
                args = SimpleNamespace(arch=arch, release='trixie', mirror='http://example.test',
                                       holo=True, holo_autologin=False, root_password=None)
                builder.install_guest(root, args, True)
                oobe.assert_not_called()
                holo.assert_called_once_with(root, arch, autologin=False, debug=False)
                sources = (root / 'etc/apt/sources.list').read_text()
                self.assertIn('trixie main contrib non-free-firmware\n', sources)
                self.assertIn('trixie-backports main contrib\n', sources)
                calls = [call.args for call in run.call_args_list]
                multiarch = ('chroot', root, 'dpkg', '--add-architecture', 'i386')
                if arch == 'amd64':
                    self.assertLess(calls.index(multiarch),
                                    calls.index(('chroot', root, 'apt-get', 'update')))
                else:
                    self.assertNotIn(multiarch, calls)

    def test_session_prefers_gamescope_and_falls_back_to_labwc(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(builder, 'seed_holo_steam') as seed, \
                patch.object(builder, 'run',
                             return_value=SimpleNamespace(stdout='  Candidate: 3.16.22\n')) as run:
            root = Path(directory)
            builder.configure_holo(root, 'amd64')
            seed.assert_called_once_with(root, 'amd64')
            self.assertIn('gamescope', run.call_args_list[1].args)
            self.assertIn('lsof', run.call_args_list[1].args)
            self.assertIn('libarchive-tools', run.call_args_list[1].args)
            run.assert_any_call('chroot', root, 'useradd', '--create-home', '--user-group',
                                '--shell', '/bin/bash', 'steamos')
            run.assert_any_call('chroot', root, 'chpasswd', input='steamos:gaben\n')
            sudoers = root / 'etc/sudoers.d/libitina-holo'
            self.assertEqual(sudoers.read_text(), 'steamos ALL=(ALL:ALL) ALL\n')
            self.assertEqual(sudoers.stat().st_mode & 0o777, 0o440)
            sshd = (root / 'etc/ssh/sshd_config.d/90-libitina-holo.conf').read_text()
            self.assertIn('Match User steamos\n    AuthenticationMethods publickey\nMatch all\n', sshd)
            lightdm = (root / 'etc/lightdm/lightdm.conf.d/90-libitina-holo.conf').read_text()
            self.assertIn('user-session=libitina-holo\n', lightdm)
            self.assertNotIn('autologin-user', lightdm)
            builder.install_holo_sessions(root, gamescope_available=True, autologin=True)
            lightdm = (root / 'etc/lightdm/lightdm.conf.d/90-libitina-holo.conf').read_text()
            self.assertIn('autologin-user=steamos\n', lightdm)
            self.assertIn('autologin-session=libitina-holo\n', lightdm)
            session = root / 'usr/local/bin/libitina-holo-session'
            bin_dir = session.parent
            labwc = bin_dir / 'labwc'
            labwc.write_text('#!/bin/sh\nprintf "labwc %s %s\\n" "$XDG_CURRENT_DESKTOP" "$*"\n')
            labwc.chmod(0o755)
            gamescope = bin_dir / 'gamescope'
            gamescope.write_text('#!/bin/sh\nprintf "gamescope %s %s\\n" "$XDG_CURRENT_DESKTOP" "$*"\n'
                                 'exit "$GAMESCOPE_STATUS"\n')
            gamescope.chmod(0o755)
            home = root / 'home/steamos'
            log_dir = home / '.local/state/libitina/holo'
            session_dir = root / 'usr/share/wayland-sessions'

            def launch(profile, gamescope_status):
                entry = (session_dir / f'{profile}.desktop').read_text()
                command = next(line for line in entry.splitlines() if line.startswith('Exec='))
                args = command.split()[1:]
                env = {'PATH': f'{bin_dir}:/usr/bin:/bin', 'HOME': str(home),
                       'GAMESCOPE_STATUS': gamescope_status}
                result = subprocess.run([session, *args], env=env)
                return result.returncode, (log_dir / f'{profile}.log').read_text()

            flags = ('/usr/local/bin/libitina-steam -steamdeck -steamos3 -gamepadui '
                     '-clientbeta steamdeck_publicbeta')
            labwc_start = (
                'labwc labwc --startup sh -c \'export GAMESCOPE_WAYLAND_DISPLAY="$WAYLAND_DISPLAY"; '
                'exec "$@"\' steam'
            )
            for status in ('0', '1'):
                result, log = launch('libitina-holo', status)
                self.assertEqual(result, 0)
                self.assertIn(f'gamescope gamescope -e -- {flags}', log)
                self.assertEqual(f'{labwc_start} {flags}' in log, status == '1')
            previous = (log_dir / 'libitina-holo.log.previous').read_text()
            self.assertIn('gamescope gamescope -e --', previous)
            self.assertNotIn('labwc labwc --startup', previous)

            profiles = {
                'default': '',
                'force-gpu': ' -cef-force-gpu',
                'x11': ' -cef-ozone-platform=x11',
                'no-sandbox': ' -no-cef-sandbox',
                'angle': ' -cef-use-gl=angle -cef-use-angle=vulkan',
                'combined': ' -cef-force-gpu -cef-ozone-platform=x11 -cef-use-gl=angle '
                            '-cef-use-angle=vulkan -no-cef-sandbox',
            }
            for compositor in ('gamescope', 'labwc'):
                for profile, overrides in profiles.items():
                    with self.subTest(compositor=compositor, profile=profile):
                        result, log = launch(f'libitina-holo-{compositor}-{profile}', '1')
                        if compositor == 'gamescope':
                            self.assertEqual(result, 1)
                            self.assertIn(f'gamescope gamescope -e -- {flags}{overrides}\n', log)
                            self.assertNotIn('labwc labwc', log)
                        else:
                            self.assertEqual(result, 0)
                            self.assertIn(f'{labwc_start} {flags}{overrides}\n', log)
                            self.assertNotIn('gamescope gamescope', log)
            result, log = launch('libitina-holo-terminal', '0')
            self.assertEqual(result, 0)
            self.assertIn('labwc labwc --session /usr/bin/foot', log)
            self.assertNotIn('libitina-steam', log)

    def test_amd64_stages_verified_beta_packages_without_running_steam(self):
        archive = b'client package'
        checksum = hashlib.sha256(archive).hexdigest()
        packages = ('steam_ubuntu12', 'bins_ubuntu12', 'steamui_websrc_all', 'bins_linuxarm64')
        files = [f'{package}.zip.{"a" * 40}' for package in packages]
        manifest = '\n'.join(f'"{package}" {{ "file" "{filename}" "sha2" "{checksum}" }}'
                             for package, filename in zip(packages, files))
        for valid in (True, False):
            with self.subTest(valid=valid), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'tmp').mkdir()
                steam = root / 'home/steamos/.local/share/Steam'
                launchers = {'steam.sh': b'#!/bin/bash\n',
                             'ubuntu12_32/steam': b'\x7fELF',
                             'steamrt64/steamwebhelper': b'\x7fELF'}
                assets = {'public/README': b'Steam', 'steamrt64/example.so': b'\x7fELF'}

                def stage_client(*args, **kwargs):
                    if args[2:6] != ('runuser', '-u', 'steamos', '--'):
                        self.assertEqual(args[2], 'chown')
                        return
                    command = args[6]
                    self.assertIn(command, {'mkdir', 'curl', 'dpkg-deb', 'cp', 'tar',
                                            'bsdtar', 'test', 'tee', 'ln'})
                    if command == 'bsdtar' and Path(args[8]).name == files[0]:
                        for name, contents in (launchers | assets).items():
                            path = steam / name
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.write_bytes(contents)
                            path.chmod(0o644)
                    if command == 'test':
                        subprocess.run(['test', '-x', root / args[-1].lstrip('/')], check=True)
                    if command != 'curl':
                        return
                    if '-o' not in args:
                        self.assertTrue(args[-1].endswith('/steam_client_steamdeck_publicbeta_ubuntu12'))
                        return SimpleNamespace(stdout=manifest)
                    if args[-1].endswith('.deb'):
                        return
                    download = root / args[args.index('-o') + 1].lstrip('/')
                    download.write_bytes(archive if valid else b'corrupt')

                with patch.object(builder, 'run', side_effect=stage_client) as run:
                    if valid:
                        builder.seed_holo_steam(root, 'amd64')
                        extractions = [call.args for call in run.call_args_list if 'bsdtar' in call.args]
                        self.assertEqual([Path(args[8]).name for args in extractions], files[:-1])
                        run.assert_any_call('chroot', root, 'runuser', '-u', 'steamos', '--',
                                            'test', '-x', '/home/steamos/.local/share/Steam/ubuntu12_32/steam')
                        for name in launchers:
                            self.assertEqual((steam / name).stat().st_mode & 0o777, 0o744)
                        for name in assets:
                            self.assertEqual((steam / name).stat().st_mode & 0o777, 0o644)
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                            builder.seed_holo_steam(root, 'amd64')
                        self.assertFalse(any('bsdtar' in call.args for call in run.call_args_list))

    def test_arm64_client_is_configured_after_verified_extraction(self):
        archive = b'steam archive'
        checksum = hashlib.sha256(archive).hexdigest()
        packages = ('steam_linuxarm64', 'bins_linuxarm64_linuxarm64', 'steamui_websrc_all',
                    'bins_misc_linuxarm64', 'runtime_steamrtarm64_linuxarm64', 'bins_ubuntu12')
        filenames = [f'{package}.zip.{"a" * 40}' for package in packages]
        manifest = '\n'.join(f'"{package}" {{ "file" "{filename}" "sha2" "{checksum}" }}'
                             for package, filename in zip(packages, filenames))
        for valid in (True, False):
            with self.subTest(valid=valid), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'tmp').mkdir()
                home = root / 'home/steamos'
                steam = home / '.local/share/Steam'
                links = home / '.steam'
                links.mkdir(parents=True)
                helpers = ('steam', 'steamwebhelper', 'steamwebhelper.sh',
                           'gldriverquery', 'vulkandriverquery', 'steamsysinfo')

                def stage_client(*args, **kwargs):
                    command = args[6] if args[2] == 'runuser' else None
                    if command == 'curl' and args[-1].endswith('/steam_client_steamdeck_publicbeta_linuxarm64'):
                        return SimpleNamespace(stdout=manifest)
                    if command == 'curl':
                        download = root / args[args.index('-o') + 1].lstrip('/')
                        download.write_bytes(archive if valid else b'corrupt')
                    if command == 'bsdtar' and Path(args[8]).name == filenames[1]:
                        runtime = steam / 'steamrtarm64'
                        runtime.mkdir(parents=True)
                        (steam / 'linuxarm64').mkdir()
                        for helper in helpers:
                            (runtime / helper).touch(mode=0o644)
                    if command == 'sh':
                        subprocess.run([*args[6:10], steam, links], check=True)
                    if command == 'mkdir':
                        for path in args[8:]:
                            (root / path.lstrip('/')).mkdir(parents=True, exist_ok=True)
                    if command == 'tee':
                        (root / args[-1].lstrip('/')).write_text(kwargs['input'])

                with patch.object(builder, 'run', side_effect=stage_client) as run:
                    if valid:
                        builder.seed_holo_steam(root, 'arm64')
                        extractions = [call.args for call in run.call_args_list if 'bsdtar' in call.args]
                        self.assertEqual([Path(args[8]).name for args in extractions], filenames[:-1])
                        self.assertTrue(all(args[2:6] == ('runuser', '-u', 'steamos', '--')
                                            for args in extractions))
                        for helper in helpers:
                            self.assertTrue((steam / 'steamrtarm64' / helper).stat().st_mode & 0o100)
                        self.assertEqual((steam / 'package/beta').read_text(), 'steamdeck_publicbeta\n')
                        self.assertFalse((steam / 'steamrt64').is_symlink())
                        self.assertEqual((links / 'sdkarm64').resolve(), steam / 'linuxarm64')
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                            builder.seed_holo_steam(root, 'arm64')
                        self.assertFalse(any('bsdtar' in call.args for call in run.call_args_list))

    def test_arm64_launcher_restarts_only_for_steam_update(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(builder, 'seed_holo_steam') as seed, \
                patch.object(builder, 'run',
                             return_value=SimpleNamespace(stdout='  Candidate: 3.16.22\n')):
            root = Path(directory)
            builder.configure_holo(root, 'arm64')
            seed.assert_called_once_with(root, 'arm64')
            launcher = root / 'usr/local/bin/libitina-steam'
            flags = ['-gamepadui', '-clientbeta', 'steamdeck_publicbeta']
            for first_exit, later_exit, expected_exit, attempts in (
                    (42, 0, 0, 2), (42, 42, 42, 3), (7, 0, 7, 1)):
                with self.subTest(first_exit=first_exit, later_exit=later_exit):
                    home = root / f'home-{first_exit}-{later_exit}'
                    runtime = home / '.local/share/Steam/steamrtarm64'
                    runtime.mkdir(parents=True)
                    steam = runtime / 'steam'
                    steam.write_text('''#!/bin/sh
printf '%s\\n' "$*" >> "$HOME/invocations"
if [ ! -f "$HOME/started" ]; then
    : > "$HOME/started"
    exit "$FIRST_EXIT"
fi
exit "$LATER_EXIT"
''')
                    steam.chmod(0o755)
                    result = subprocess.run([launcher, *flags], capture_output=True, text=True,
                                            env={'HOME': str(home), 'FIRST_EXIT': str(first_exit),
                                                 'LATER_EXIT': str(later_exit)}, timeout=5)
                    self.assertEqual(result.returncode, expected_exit)
                    self.assertEqual((home / 'invocations').read_text().splitlines(),
                                     [' '.join(flags)] * attempts)
