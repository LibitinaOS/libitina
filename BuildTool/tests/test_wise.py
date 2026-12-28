# SPDX-License-Identifier: GPL-3.0-or-later
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_cleanup import builder

spec = importlib.util.spec_from_file_location(
    'wise_installer', Path(builder.__file__).resolve().parents[1] / 'Wise/install.py')
wise = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = wise
spec.loader.exec_module(wise)


class WiseTests(unittest.TestCase):
    def test_iso_requires_wise_and_only_full_keeps_system_options(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'wise.iso'
            base = ['BuildTool/main.py', '--_mount-namespace', 'iso', str(output)]
            with patch.object(sys, 'argv', base), self.assertRaises(SystemExit) as error:
                builder.main()
            self.assertEqual(error.exception.code, 2)
            for variant in ('wise', 'wise_full'):
                with self.subTest(variant=variant), \
                        patch.object(sys, 'argv', base + [
                            '--variant', variant, '--rootless', '--recovery', '--holo',
                            '--holo-autologin', '--debug', '--splash-hold', '5']), \
                        patch.multiple(builder, require=Mock(), require_cross_emulation=Mock(),
                                       check_build_storage=Mock(), finalize_output=Mock()), \
                        patch.object(builder.os, 'geteuid', return_value=0), \
                        patch.object(builder, 'build_wise_media') as build, \
                        patch.object(builder, 'build_directory',
                                     return_value=contextlib.nullcontext(Path(temp))):
                    builder.main()
                    _, args = build.call_args.args
                    self.assertEqual(args.variant, variant)
                    self.assertTrue(args.debug)
                    for flag in ('rootless', 'recovery', 'holo', 'holo_autologin'):
                        self.assertEqual(getattr(args, flag), variant == 'wise_full')
                    self.assertEqual(args.splash_hold, 5 if variant == 'wise_full' else 0)

    def test_bundle_only_writes_payload_archive_without_live_media(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            output = work / 'bundle.tar.gz'
            argv = ['BuildTool/main.py', '--_mount-namespace', 'tar.gz', str(output),
                    '--variant', 'wise_bundle', '--rootless', '--recovery', '--splash-hold', '5']
            members = ('libitina-info', 'system.tar.gz', 'recovery.tar.gz')

            def export(payload, destination, args):
                self.assertEqual(payload, work / 'payload')
                self.assertTrue(args.rootless and args.recovery)
                self.assertEqual(args.splash_hold, 5)
                bundle = destination / 'wise'
                bundle.mkdir(parents=True)
                for member in members:
                    (bundle / member).touch()

            with patch.object(sys, 'argv', argv), \
                    patch.object(builder.os, 'geteuid', return_value=0), \
                    patch.multiple(builder, require=Mock(), require_cross_emulation=Mock(),
                                   check_build_storage=Mock(), finalize_output=Mock(),
                                   build_wise_media=Mock()), \
                    patch.object(builder, 'build_directory', return_value=contextlib.nullcontext(work)), \
                    patch.object(builder, 'export_wise_bundle', side_effect=export):
                builder.main()
                builder.build_wise_media.assert_not_called()
                for command in ('losetup', 'blkid', 'blockdev', 'mksquashfs'):
                    builder.require.assert_any_call(command)
            with tarfile.open(output) as archive:
                self.assertEqual(set(archive.getnames()) - {'.'}, {f'./{name}' for name in members})

            for disk_format in ('iso', 'img', 'qcow2'):
                with self.subTest(format=disk_format), \
                        patch.object(sys, 'argv', argv[:2] + [disk_format] + argv[3:]), \
                        self.assertRaises(SystemExit) as error:
                    builder.main()
                self.assertEqual(error.exception.code, 2)

    def test_wise_live_environment_inherits_debug_settings(self):
        for variant in ('wise', 'wise_full'):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temp:
                work = Path(temp)
                args = builder.argparse.Namespace(
                    variant=variant, format='img', output=work / 'wise.img', arch='amd64',
                    hostname='system', rootless=True, recovery=True,
                    debug=True, root_password='custom')

                def build_recovery(live, live_args, *, wise_media):
                    self.assertTrue(wise_media)
                    self.assertTrue(live_args.debug)
                    self.assertEqual(live_args.root_password, 'custom')
                    self.assertEqual(live_args.hostname, 'wise')
                    self.assertFalse(live_args.rootless)
                    self.assertFalse(live_args.recovery)
                    artifacts = live / 'recovery'
                    artifacts.mkdir()
                    for name in ('vmlinuz', 'initrd.img', 'recovery.squashfs'):
                        (artifacts / name).touch()
                    return artifacts

                with patch.object(builder, 'build_recovery', side_effect=build_recovery), \
                        patch.object(builder, 'build_wise_raw'), \
                        patch.object(builder, 'export_wise_bundle') as export:
                    builder.build_wise_media(work, args)
                if variant == 'wise_full':
                    export.assert_called_once_with(work / 'payload', work / 'media', args)
                else:
                    export.assert_not_called()

    def test_iso_catalog_requires_hybrid_boot_entries(self):
        efi = 'El Torito boot img :   2  UEFI  y none  0x0000  0x00  5760  100\n'
        bios = 'El Torito boot img :   1  BIOS  y none  0x0000  0x00     4  200\n'
        gpt = 'System area summary: MBR protective-msdos-label GPT\n'
        hybrid = 'System area summary: MBR protective-msdos-label grub2-mbr GPT\n'
        builder.validate_wise_iso(efi + gpt, 'arm64')
        builder.validate_wise_iso(efi + bios + hybrid, 'amd64')
        with self.assertRaisesRegex(RuntimeError, 'BIOS'):
            builder.validate_wise_iso(efi + gpt, 'amd64')
        with self.assertRaisesRegex(RuntimeError, 'USB partition table'):
            builder.validate_wise_iso(efi, 'arm64')

    def test_bundle_checksums_and_extracts_system_and_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            system = root / 'filesystem'
            system.mkdir()
            (system / 'sample').write_text('system payload')
            archive = root / 'system.tar.gz'
            builder.make_tarball(system, archive)
            payload = root / 'recovery.squashfs'
            payload.write_bytes(b'compressed filesystem placeholder')
            recovery = root / 'recovery.tar.gz'
            with tarfile.open(recovery, 'w:gz') as stream:
                stream.add(payload, arcname=payload.name)
            files = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in (archive, recovery)}
            volumes = {
                role: {'size': wise.MIB, 'uuid': '1234-ABCD',
                       'partuuid': f'12345678-1234-1234-1234-{index:012d}'}
                for index, role in enumerate(('fat', 'system', 'recovery', 'home'), 1)
            }
            manifest = root / 'libitina-info'
            manifest.write_text(json.dumps({
                'target_architecture': 'amd64', 'is_rootless': True, 'has_recovery': True,
                'wise_bundle': {'version': 1, 'volumes': volumes, 'sha256': files}}))
            work = root / 'work'
            work.mkdir()
            with wise.ImageSource(manifest).open(work) as (image, fingerprint):
                self.assertEqual(image.system_archive, archive)
                self.assertEqual(tuple(image.volumes), ('fat', 'system', 'recovery', 'home'))
                self.assertEqual(Path(image.volumes['recovery'].node).read_bytes(), payload.read_bytes())
                installed = root / 'installed'
                installed.mkdir()
                wise.extract_system(image.system_archive, installed)
                self.assertEqual((installed / 'sample').read_text(), 'system payload')
            with wise.ImageSource(archive).open(work, fingerprint):
                pass
            ota = root / 'ota'
            ota.mkdir()
            for path in (manifest, archive, recovery):
                (ota / path.name).write_bytes(path.read_bytes())
            (work / 'bundle-recovery.squashfs').unlink()
            with wise.open_ota_bundle(None, work, home_root=root) as (update, _):
                self.assertEqual(update.system_archive, ota / archive.name)
                self.assertFalse((work / 'bundle-recovery.squashfs').exists())
            (ota / recovery.name).unlink()
            with self.assertRaises(FileNotFoundError):
                with wise.open_ota_bundle(None, work, home_root=root):
                    pass
            archive.write_bytes(b'changed archive')
            with self.assertRaisesRegex(wise.InstallError, 'changed between reads'):
                with wise.ImageSource(manifest).open(work, fingerprint):
                    pass

    def test_export_wise_bundle_creates_media_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            media = work / 'media'
            args = builder.argparse.Namespace(rootless=True, recovery=False)
            parts = [work / role for role in ('fat', 'system', 'home')]
            run = builder.run

            def build_disk(root, args, disk, *, expand):
                disk.touch()
                builder.write(root, '/etc/libitina-info', json.dumps({
                    'target_architecture': 'arm64', 'is_rootless': True, 'has_recovery': False}))

            def probe(*argv, **kwargs):
                command, *_ = argv
                if command == 'blockdev':
                    return Mock(stdout=str(wise.MIB))
                if command == 'blkid':
                    value = '1234-ABCD' if argv[2] == 'UUID' else str(wise.uuid.uuid4())
                    return Mock(stdout=value)
                return run(*argv, **kwargs)

            with patch.object(builder, 'build_disk', side_effect=build_disk), \
                    patch.object(builder, 'disk_partitions',
                                 return_value=contextlib.nullcontext(parts)), \
                    patch.object(builder, 'mounted', return_value=contextlib.nullcontext()), \
                    patch.object(builder, 'run', side_effect=probe):
                builder.export_wise_bundle(work / 'payload', media, args)

            manifest = media / 'wise/libitina-info'
            with wise.ImageSource(manifest).open(work) as (image, _):
                self.assertEqual(image.system_archive, media / 'wise/system.tar.gz')
                self.assertEqual(image.arch, 'arm64')

    def test_upgrade_overlay_keeps_login_and_network_settings_and_masks_completed_oobe(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            upper, previous, staged = (root / name for name in ('upper', 'previous', 'staged'))
            for directory in (upper, previous, staged):
                directory.mkdir()
            retained = ('etc/passwd', 'etc/shadow', 'etc/hostname',
                        'etc/NetworkManager/system-connections/wifi.nmconnection',
                        'var/lib/AccountsService/users/test', 'var/lib/libitina/setup-complete')
            dropped = ('usr/bin/custom-program', 'var/lib/dpkg/status',
                       'etc/NetworkManager/dispatcher.d/custom')
            for name in retained + dropped:
                for directory in (upper, previous):
                    builder.write(directory, name, 'preserved data', 0o600)
            # Ignore old base defaults and symlinks that point outside a whitelisted subtree.
            builder.write(previous, 'etc/lightdm/lightdm.conf.d/default.conf', 'old default')
            outside = root / 'outside'
            outside.mkdir()
            builder.write(outside, 'machine-id', 'external data')
            builder.write(outside, 'libitina-oobe', 'outside the overlay')
            for directory in (upper, previous):
                (directory / 'var/lib/dbus').symlink_to(outside)
                (directory / 'etc/localtime').symlink_to('/usr/share/zoneinfo/UTC')
                (directory / 'etc/sudoers.d').symlink_to(outside)
            with patch.object(wise.os, 'mknod') as whiteout:
                wise.copy_upgrade_overlay(upper, previous, staged)
            for name in retained:
                self.assertEqual((staged / name).read_text(), 'preserved data')
                self.assertEqual((staged / name).stat().st_mode & 0o777, 0o600)
            for name in (*dropped, 'var/lib/dbus', 'etc/lightdm/lightdm.conf.d/default.conf'):
                self.assertFalse((staged / name).exists())
            self.assertEqual((staged / 'etc/localtime').readlink(),
                             Path('/usr/share/zoneinfo/UTC'))
            self.assertEqual({call.args[0] for call in whiteout.call_args_list},
                             {staged / name for name in wise.OOBE_PATHS})
            self.assertFalse((staged / 'etc/sudoers.d').is_symlink())
            self.assertEqual((outside / 'libitina-oobe').read_text(), 'outside the overlay')

    def test_activating_clean_overlay_keeps_personal_files(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            staged = state / '.wise-overlay-test'
            builder.write(state, 'home/user/document', 'personal')
            builder.write(state, 'upper/usr/bin/obsolete', 'old')
            builder.write(state, 'work/old-entry', 'old')
            builder.write(staged, 'upper/etc/hostname', 'retained')
            (staged / 'work').mkdir()
            wise.activate_upgrade_overlay(state, staged)
            self.assertEqual((state / 'home/user/document').read_text(), 'personal')
            self.assertEqual((state / 'upper/etc/hostname').read_text(), 'retained')
            self.assertFalse((state / 'upper/usr/bin/obsolete').exists())
            self.assertEqual(list((state / 'work').iterdir()), [])

    def test_archive_partition_plan_uses_rest_of_selected_extent_for_home(self):
        image = wise.Image({
            role: wise.Volume(role, '', size * wise.MIB, '', '')
            for role, size in (('fat', 32), ('system', 256), ('recovery', 64), ('home', 128))
        }, 'amd64', True, Path('system.tar.gz'))
        sectors_per_mib = wise.MIB // 512
        for scheme in ('gpt', 'dos'):
            with self.subTest(scheme=scheme):
                layout = {'label': scheme, 'sectorsize': 512, 'partitions': [
                    {'node': '/dev/mock1', 'start': sectors_per_mib, 'size': 512 * sectors_per_mib,
                     'type': '7'},
                ]}
                plan = wise.partition_plan('/dev/mock', 2048 * wise.MIB, 512, layout,
                                           False, 'bios', image)
                home = plan.parts[-1]
                self.assertEqual(home.role, 'home')
                self.assertEqual(home.end, (2047 if scheme == 'gpt' else 2048) * sectors_per_mib)
                self.assertGreater(home.size * 512, image.volumes['home'].size)
                if scheme == 'dos':
                    self.assertEqual(plan.parts[0].role, 'extended')
                    self.assertEqual(plan.parts[0].end, home.end)

    def test_updating_last_dos_logical_home_can_grow_its_extended_container(self):
        layout = {'label': 'dos', 'sectorsize': 512, 'partitions': [
            {'node': '/dev/mock1', 'start': 2048, 'size': 16384, 'type': '7'},
            {'node': '/dev/mock2', 'start': 18432, 'size': 120000, 'type': 'f'},
            {'node': '/dev/mock7', 'start': 20480, 'size': 16000, 'type': '83'},
            {'node': '/dev/mock8', 'start': 38912, 'size': 12000, 'type': '83'},
        ]}
        self.assertEqual(wise.plan_home_growth(layout, 128 * wise.MIB, '/dev/mock8'),
                         [('/dev/mock2', 243712), ('/dev/mock8', 223232)])
        self.assertEqual(wise.plan_home_growth(layout, 128 * wise.MIB, '/dev/mock7'), [])
        layout['partitions'].append(
            {'node': '/dev/mock3', 'start': 200000, 'size': 12000, 'type': '7'})
        self.assertEqual(wise.plan_home_growth(layout, 128 * wise.MIB, '/dev/mock8'),
                         [('/dev/mock2', 181568), ('/dev/mock8', 161088)])

    def test_rootless_update_preserves_partition_table_personal_files_and_efi(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            system = wise.Volume('', '/dev/mock2', wise.MIB, '2222', '0022')
            home = wise.Volume('', '/dev/mock4', wise.MIB, '4444', '0044')
            recovery = wise.Volume('', '/dev/mock3', wise.MIB, '', '0033')
            fat = wise.Volume('', '/dev/mock1', wise.MIB, '1111', '0011')
            target = wise.UpdateTarget(system, home, recovery, fat)
            layout = {'label': 'gpt', 'sectorsize': 512, 'partitions': [
                {'node': volume.node, 'size': 2048, 'start': index * 2048, 'type': 'mock'}
                for index, volume in enumerate((fat, system, recovery, home), 1)]}
            identity = ('1:1', 128 * wise.MIB, '1')
            image = wise.Image({
                'system': system, 'home': home, 'recovery': recovery}, 'amd64', True,
                work / 'system.tar.gz')
            source = Mock()
            source.open.side_effect = lambda *args: contextlib.nullcontext((image, 'fingerprint'))
            stubs = dict(table=Mock(return_value=layout), disk_snapshot=Mock(return_value=identity),
                         check_windows_source=Mock(),
                         detect_update_target=Mock(return_value=(target, 'amd64')),
                         check_architecture=Mock(), require=Mock(), show_recovery_space=Mock(),
                         save_existing_boot=Mock(return_value=work / 'previous'),
                         prepare_recovery=Mock(return_value=work / 'new-recovery'),
                         plan_home_growth=Mock(return_value=[]),
                         home_filesystem_size=Mock(return_value=home.size),
                         verify_partition=Mock(), command=Mock(), extract_system=Mock(),
                         mount=Mock(side_effect=lambda *args: contextlib.nullcontext(work)),
                         stage_upgrade_overlay=Mock(
                             side_effect=lambda *args: contextlib.nullcontext((work, work / 'stage'))),
                         activate_upgrade_overlay=Mock(),
                         configure_main=Mock(), build_boot_config=Mock(), copy_volume=Mock(),
                         partition_command=Mock(), install_boot=Mock())
            with patch.multiple(wise, **stubs):
                with self.assertRaises(wise.InstallCancelled):
                    wise.update_disk(source, '/dev/mock', identity, work, lambda plan: False)
                wise.command.assert_not_called()
                wise.stage_upgrade_overlay.assert_not_called()
                wise.activate_upgrade_overlay.assert_not_called()
                confirm = Mock(return_value=True)
                wise.update_disk(source, '/dev/mock', identity, work, confirm)
                plan, = confirm.call_args.args
                self.assertEqual(wise.confirmation_action(plan), 'UPDATE')
                self.assertEqual([part.role for part in plan.parts], ['system', 'recovery'])
                wise.partition_command.assert_not_called()
                wise.install_boot.assert_not_called()
                wise.copy_volume.assert_called_once_with(work / 'new-recovery', recovery.node)
                wise.activate_upgrade_overlay.assert_called_once_with(work, work / 'stage')
                wise.command.assert_any_call('mkfs.ext4', '-F', '-L', 'DEBROOT', '-U',
                                             system.uuid, system.node)
                self.assertTrue(all(call.args[0] == system.node for call in wise.mount.call_args_list))
                self.assertFalse(wise.configure_main.call_args.kwargs['write_recovery_env'])

                for stub in stubs.values():
                    stub.reset_mock()
                with patch.object(wise, 'open_ota_bundle',
                                  side_effect=lambda *args, **kwargs: contextlib.nullcontext(
                                      (image, 'fingerprint'))) as bundle:
                    wise.update_disk(None, '/dev/mock', identity, work, None,
                                     booted_recovery=recovery.node)
                    bundle.assert_called_with(home, work, 'fingerprint',
                                              home_root=work / 'upgrade-state')
                wise.plan_home_growth.assert_not_called()
                wise.home_filesystem_size.assert_not_called()
                wise.prepare_recovery.assert_not_called()
                wise.copy_volume.assert_not_called()
                wise.save_existing_boot.assert_called_once_with(target, work, preserve_recovery=True)
                for name in ('vmlinuz', 'initrd.img'):
                    wise.command.assert_any_call('cp', '-a', work / 'previous/boot/recovery' / name,
                                                 work / 'boot/recovery' / name)
