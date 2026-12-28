# Building images

BuildTool runs DeNura inside the guest to rebrand its OS release as LibitinaOS.
DeNura also brands the TTY and serial console login banners as LibitinaOS.
It also runs `Applications/install.py --system`, installing all complete bundled
applications under `/usr/share/libitina/applications` with desktop entries in
`/usr/share/applications`, available to every user. Application selection and
shared backend files follow the application's existing installer.

LibitinaOS images include Forum's WebKitGTK runtime and Resonance's GStreamer
playback dependencies.

Both bundled Deletescape UI GTK themes are installed globally in `/usr/share/themes`.
The light `DeletescapeUi` theme is the default through GTK settings and GSettings.
Skeleton home settings apply it to `defaultuser0` and accounts created by setup.

Run on a Linux amd64 or arm64 host as root. The default target remains amd64.
Tarballs, raw IMG and QCOW2 outputs support `--arch amd64` and `--arch arm64`.
Completed output files belong to the user and group that invoked `sudo`, with
permissions `0644` (owner read/write, everyone else read). When run directly as
root, output files remain owned by root.

On Debian, install the common host tools:

```sh
sudo apt install python3 git debootstrap coreutils mount util-linux parted udev e2fsprogs dosfstools qemu-utils tar gzip
```

To cross-build on Debian Trixie, also enable QEMU user emulation:

```sh
sudo apt install qemu-user qemu-user-binfmt
sudo systemctl restart systemd-binfmt
```

Older Debian releases use `qemu-user-static` and `binfmt-support`. The builder
requires an enabled `qemu-aarch64` (or `qemu-x86_64` for the reverse direction)
handler under `/proc/sys/fs/binfmt_misc`, including the `F` flag. It checks this
before creating images. It does not change host binfmt registrations itself.
Containers need binfmt configured by the host and privileges for mount namespaces,
loop devices, and filesystem mounts.

```sh
sudo python3 BuildTool/main.py qcow2 ./libitina-arm64.qcow2 --arch arm64
sudo python3 BuildTool/main.py img ./libitina-arm64.img --arch arm64
sudo python3 BuildTool/main.py tar.gz ./libitina-arm64.tar.gz --arch arm64
```

Root filesystem tarballs preserve numeric ownership, permissions, links, device
nodes, ACLs and extended attributes such as file capabilities. To restore that
metadata, extract as root into an empty directory on a filesystem that supports it.

```sh
mkdir libitina-root
sudo tar --extract --gzip --file=libitina-arm64.tar.gz --directory=libitina-root \
  --numeric-owner --same-permissions --acls --xattrs --xattrs-include='*'
```

Cross builds use debootstrap's foreign stage followed by an emulated second stage.
Registered QEMU interpreters handle subsequent guest executables, including package
maintainer scripts. No emulator is copied into the guest. Native builds do not
require QEMU user emulation. Guest packages are selected for the target architecture.

Disk images use GPT and UEFI with the architecture's fallback loader:
`EFI/BOOT/BOOTX64.EFI` on amd64, `EFI/BOOT/BOOTAA64.EFI` on arm64.
GRUB boots the main system after a three-second hidden timeout. Tap **Esc**
or hold **Shift** during startup to show the boot menu.
ARM64 images target generic UEFI machines/VMs (for example QEMU virt with AAVMF),
not device-specific phone or Raspberry Pi boot firmware.
Use ARM64 firmware and virtual hardware when booting an ARM64 image.

Build storage defaults to `/var/tmp`, ignoring TMPDIR. Select disk-backed storage
with `--work-dir PATH`; `/tmp` and RAM filesystems are rejected for storage and
output unless `--force-tmp` is explicit. That override uses normal Python temporary
directory selection when `--work-dir` is omitted. The raw disk defaults to 16 GiB,
QCOW2 to 20 GiB, and the root partition to 10 GiB. Use `--size` to set the
disk capacity in GiB for either image format. Allow space for both the raw
staging image and final output during QCOW2 conversion.

## Wi-Fi and Bluetooth

LibitinaOS, RecoveryOS, and Wise images include Intel Wi-Fi firmware and BlueZ,
including the Dell Bluetooth HID-to-HCI udev helper. This covers the
Intel WiFi Link 5100 and 5300 options on the Latitude E6500.

For the Dell Wireless 1397 or 1510, check the PCI ID with `lspci -nnk`. Cards
using the `b43` driver need Debian's separate firmware installer. From the
installed system, connect over Ethernet or USB tethering, then run
`sudo apt update` and `sudo apt install firmware-b43-installer`. The package
uses Debian's `contrib` archive and downloads the firmware for the detected
card. Reboot after installation.
[Debian Broadcom Wi-Fi guide](https://wiki.debian.org/bcm43xx)

## Holo gaming images

Pass `--holo` to install Steam and boot to the LightDM session picker. Select
a session and sign in as `steamos` with the default password `gaben`.
Add `--holo-autologin` to go straight into the **Libitina Holo** session.
That session tries embedded Gamescope first and uses Labwc if Gamescope is
unavailable or exits with an error. Debian Trixie builds get Gamescope from
`trixie-backports`.

```sh
sudo python3 BuildTool/main.py img ./libitina-holo-amd64.img --holo
sudo python3 BuildTool/main.py img ./libitina-holo-arm64.img --holo --arch arm64
```

The build prepares `/home/steamos/.local/share/Steam` and `~/.steam` links
owned by `steamos`. Both architectures stage the native client and shared
packages from Valve's Steam Deck public beta manifest and verify each archive
before extraction. The amd64 build also installs Debian's Steam launcher and
keeps Valve's bootstrap archive for first launch. All Steam sessions use
`-steamdeck -steamos3 -gamepadui -clientbeta steamdeck_publicbeta`. Steam can
verify or update the client and download additional runtimes on first launch.
Players sign in to their own Steam accounts.

### Troubleshooting a black screen

LightDM offers Gamescope and Labwc sessions with the default CEF settings,
forced GPU acceleration, X11 via Ozone, ANGLE Vulkan, the CEF sandbox disabled,
or all four overrides combined. **Libitina Holo (Terminal)** opens a terminal
without starting Steam.

Press **Ctrl+Alt+F2** at a black screen and sign in as `steamos` with `gaben`.
Each launcher writes stdout and stderr to a session-specific file under
`~/.local/state/libitina/holo/` by default and retains the previous launch as
`.log.previous`. Steam's own logs are under `~/.local/share/Steam/logs/`.
Run `ls -lt ~/.local/state/libitina/holo/` in the terminal to find the most
recent session. SSH login for `steamos` uses a public key from
`~/.ssh/authorized_keys`.

Use amd64 for Steam Deck and Steam Machine development and arm64 for Steam
Frame development. These are generic UEFI images. Device boot, Frame VR
integration, and game compatibility still need hardware validation.

## Semi-immutable disk images

Pass `--rootless` with `img` or `qcow2` to mount the system partition read-only and
use a persistent OverlayFS root. Install `fdisk` on a Debian build host for its
`sfdisk` command.

```sh
sudo apt install fdisk
sudo python3 BuildTool/main.py qcow2 ./libitina-rootless.qcow2 --rootless
```

At boot, the initramfs mounts the home partition and uses it for both the
overlay's writable layer and `/home`. System changes such as edits to `/etc`
and files in `/home` survive reboot. A fresh home volume restores the initial
setup account and launches first-boot setup. With `--holo`, it restores the
`steamos` home and opens the Holo login screen. GRUB loads the kernel and initramfs
from the read-only system partition, so boot artifact updates require updating
the base image offline. `--rootless` can be combined with `--recovery`.

### Offline factory reset

Resetting the home partition erases all user files and system changes stored
there. Boot another Linux system with `systemd-repart` and `mkfs.ext4` installed.
Identify the Libitina disk with `lsblk`, then mount its system partition (the
second partition) read-only at `/mnt/libitina`. Copy the reset definition and
unmount all partitions on the Libitina disk before running `systemd-repart`.
Substitute the whole Libitina disk for `/dev/sdX` below.

```sh
repart_defs=$(mktemp -d)
cp /mnt/libitina/usr/lib/libitina/repart.d/10-home.conf "$repart_defs/"
sudo umount /mnt/libitina
sudo systemd-repart --definitions="$repart_defs" --factory-reset=yes /dev/sdX
```

Check that the preview targets only `DEBHOME`, then apply the reset. The system,
EFI, and optional RecoveryOS partitions are retained.

```sh
sudo systemd-repart --definitions="$repart_defs" --factory-reset=yes --dry-run=no /dev/sdX
```

## RecoveryOS

Install `squashfs-tools` on the build host, then pass `--recovery`:

```sh
sudo apt install squashfs-tools
sudo python3 BuildTool/main.py qcow2 ./libitina.qcow2 --recovery --hostname libitina
sudo python3 BuildTool/main.py tar.gz ./recovery.tar.gz --recovery --hostname libitina
```

IMG and QCOW2 builds with `--recovery` reserve 2 GiB for a separate RecoveryOS
partition. Run `sudo libitina-recovery` from the main system to reboot into
RecoveryOS once. The following reboot returns to the main system. You can also
select **Libitina RecoveryOS** from the GRUB menu. RecoveryOS includes the Wise
GTK installer and opens Foot on a normal boot.

For an unattended update of a rootless installation, copy the contents of the
`wise/` directory from matching `wise_full` media into `ota/` at the root of the
home partition, or extract a matching `wise_bundle` archive directly there.
Build either variant with `--rootless --recovery`. The directory must contain
`libitina-info`, `system.tar.gz`, and `recovery.tar.gz`. Run
`sudo libitina-recovery ota` to reboot into Wise's fullscreen update screen.
Wise checks the bundle and updates the installed system automatically. The update
preserves personal files and skips home expansion and RecoveryOS replacement.

Before NetworkManager starts, RecoveryOS imports the paired main system's
NetworkManager settings and saved system connection profiles, including Wi-Fi
profiles. It reads the system partition and any `--rootless` overlay read-only
and writes the copies to the temporary recovery system. If import fails,
NetworkManager still starts. The standalone tarball starts with its own settings.

The recovery kernel and initramfs are stored in the main system's
`/boot/recovery` directory. The recovery partition comes before `/home`, so
`/home` can still expand on a flashed IMG.
These builds download the Debian base once and copy it locally before installing
each system's packages.

A tarball build with `--recovery` contains the standalone RecoveryOS
`recovery.squashfs`, `vmlinuz`, and `initrd.img`. To boot it with your own
bootloader, place the SquashFS image on a dedicated partition and boot the
included kernel and initramfs with `root=PARTUUID=<partition-uuid> rootfstype=squashfs ro`.

RecoveryOS uses the configured hostname and opens Foot in a root labwc
session. Its SquashFS base is read-only. The live root is writable through a
RAM-backed overlay, so changes made there disappear on reboot.

## Wise installer media

Use `--variant wise` for a RecoveryOS-based live installer. It boots directly
into Wise and lets you select an installation source. Options for the installed
system, such as `--rootless`, `--holo`, `--recovery`, and `--root-size`, are
ignored for this variant. Architecture, Debian release, mirror, and build
storage settings still apply.

`--debug` enables SSH password login in the Wise live environment for either
variant. The default root password is `debug` and can be overridden with
`--root-password`. On `wise_full`, debug settings also apply to the bundled
installation.

Use `--variant wise_full` to include an offline LibitinaOS payload. The same
options as a regular disk build configure the installed system. For example,
`--recovery` includes RecoveryOS in the installed system, and `--size` and
`--root-size` set the target layout rather than the size of the installer
media. BuildTool stages a system disk in the work directory, so allow enough
scratch space for both the staging disk and the compressed media.

```sh
sudo python3 BuildTool/main.py iso ./wise-amd64.iso --variant wise
sudo python3 BuildTool/main.py iso ./wise-full-amd64.iso --variant wise_full --rootless --recovery
sudo python3 BuildTool/main.py img ./wise-full-arm64.img --variant wise_full --arch arm64
```

Use `--variant wise_bundle` with `tar.gz` to export just the offline payload.
The archive contains `libitina-info`, `system.tar.gz`, and, with `--recovery`,
`recovery.tar.gz` at its top level. BuildTool still stages the system disk to
produce the bundle's partition metadata.

```sh
sudo python3 BuildTool/main.py tar.gz ./wise-bundle.tar.gz --variant wise_bundle --rootless --recovery
```

Run `python3 Misc/download_bundle.py` to download the latest amd64 Trixie
rootless debug bundle from GitHub Actions into your home directory.
Use `--arch`, `--release`, `--no-rootless`, or `--no-debug` to select another
artifact. For GitHub Actions downloads, export `GH_AUTH` with a GitHub token
that can read Actions artifacts, or sign in with `gh auth login`. All three
utilities use `GH_AUTH` when it is set.

On a rootless LibitinaOS installation with OTA-capable RecoveryOS, run
`python3 Misc/install_ota.py` to stage and install an update from the terminal.
Choose a GitHub Actions bundle matching the installed release, architecture,
and debug setting, or enter a trusted HTTPS URL for a bundle tarball. After
Polkit authentication, the utility downloads with `aria2c` if available or
`curl` otherwise, verifies and stages the bundle on the home partition, then
reboots into RecoveryOS. Use only bundles from sources you trust.

The `wise` and `wise_full` variants support `iso`. The ISO is a hybrid disk image produced by
GRUB and xorriso. On amd64 it supports legacy BIOS and 64-bit UEFI. On arm64 it
supports UEFI. Use a raw image writer such as balenaEtcher, Rufus in DD mode, or
`dd` to write the ISO to a USB drive. The resulting USB replaces the drive's
existing contents. The unsigned loader requires Secure Boot to be disabled.
Wise `img` and `qcow2` outputs use UEFI.

Wise automatically finds `wise/libitina-info` on its live medium. The manifest
describes the target partition layout and contains checksums for
`system.tar.gz` and, when included, `recovery.tar.gz`. Keep these files together
when copying the bundle to another device. You can select either
`libitina-info` or `system.tar.gz` from the bundle. Wise also accepts the
existing BuildTool raw installation IMGs.

When installing from the archive bundle into unallocated space, Wise gives
`/home` the remaining space in the selected contiguous extent.

To update an existing rootless installation, boot Wise, select a rootless
source for the same architecture and RecoveryOS layout, and choose **Update an
existing rootless installation**. Wise verifies the existing partitions before
offering an update. It rewrites the system and any RecoveryOS partition and
resets the writable system overlay stored alongside `/home`. Wise keeps
personal files in `/home` and retains whitelisted overlay settings such as user
accounts, LightDM and Belle setup state, NetworkManager connection profiles,
hostname, machine identity, locale, keyboard, timezone, and SSH host keys.
System-wide package changes and other overlay files are discarded.
An update also grows `/home` into immediately adjacent free space when
possible. The review screen shows any planned expansion.
The target disk must be unmounted. In the CLI, select the same operation with
`Wise/install.py --mode update`.
