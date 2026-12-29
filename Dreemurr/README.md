# dreemurr

A compositor used as a testing ground for new smithay features.
For a simple example compositor consider reading [smallvil](https://github.com/Smithay/smithay/tree/master/smallvil)

## Dependencies

You'll need to install the following dependencies (note, that those package
names may vary depending on your OS and linux distribution):

- `libwayland`
- `libxkbcommon`

#### These are needed for the "Udev/DRM backend"

- `libudev`
- `libinput`
- `libgbm`
- [`libseat`](https://git.sr.ht/~kennylevinsen/seatd)

If you want to enable X11 support (to run X11 applications within dreemurr),
then you'll need to install the following packages as well:
    - `xwayland`

## Build and run

You can run it with cargo after having cloned this repository:

```
cd dreemurr;

cargo run -- --{backend}
```

The currently available backends are:

- `--x11`: start dreemurr as an X11 client. This allows you to run the compositor inside an X11 session or any compositor supporting XWayland. Should be preferred over the winit backend where possible.
- `--winit`: start dreemurr as a [Winit](https://github.com/tomaka/winit) application. This allows you to run it
  inside of an other X11 or Wayland session.
- `--tty-udev`: start dreemurr in a tty with udev support. This is the "traditional" launch of a Wayland
  compositor. Note that this requires you to start dreemurr as root if your system does not have logind
  available.

### Run Dreemurr with YuiHirasawa

From the repository root, run:

```sh
./Dreemurr/run-yui.sh
```

The launcher builds Dreemurr in release mode, starts it with the nested Winit backend, and opens
YuiHirasawa on the new Wayland socket. Closing either program stops the other.
Pass `--x11` for the nested X11 backend or `--tty-udev` from a TTY for the native
DRM backend. Set `DREEMURR_BIN` to an existing Dreemurr executable to skip the
build. The launcher lets Mesa select the compositor renderer even if the host session
sets `LIBGL_ALWAYS_SOFTWARE`. Set `DREEMURR_SOFTWARE_RENDERING=1` to
force software rendering for Dreemurr.

With Yui running in Dreemurr:

- Tap **Super** to open the launcher.
- Press **Super+C** for Control Center or **Super+L** for Yui's lock screen.
- Press **Super+number** to switch among the workspaces configured for the desktop shell.
- Press **Super+Shift+S** to select a region and copy it as a PNG. This shortcut uses
  `slurp`, `grim`, and `wl-copy`.

### Supported Environment Variables

| Variable                      | Example         | Backends  |
|-------------------------------|-----------------|-----------|
| dreemurr_DRM_DEVICE              | /dev/dri/card0  | tty-udev  |
| dreemurr_DISABLE_10BIT           | any             | tty-udev  |
| dreemurr_DISABLE_DIRECT_SCANOUT  | any             | tty-udev  |
| dreemurr_GLES_DISABLE_INSTANCING | any             | tty-udev  |
| dreemurr_NO_VULKAN               | 1,true,yes,y    | x11       |
| SMITHAY_USE_LEGACY            | 1,true,yes,y    | tty-udev  |
| SMITHAY_VK_VERSION            | 1.3             |           |
