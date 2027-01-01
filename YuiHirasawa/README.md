# Yui display settings

Install Yui from a permanent checkout (the registered session points into this
folder). Run the installer as your normal login user; it uses `doas` or `sudo`
for system writes. Running as root is also supported, with `SUDO_USER` or
`DOAS_USER` selecting the user for optional autostart setup.

- Debian: `./install-debian.sh`
- postmarketOS: `./install-postmarketos.sh`
- Other Linux distributions, with dependencies installed manually:
  `./install-generic.sh`

All three register **YuiHirasawa** as an additional Wayland login session without
replacing Labwc's existing session. Add `--force-legacy` to also manage a launcher
block in the user's Labwc autostart. Repeated runs replace that block and preserve
other commands and file permissions. `XDG_CONFIG_HOME` is honored when absolute.

The generic installer installs no packages and requires Bash, `/usr/bin/python3`,
and standard Unix tools. Supply Labwc, Python bindings for GObject/GTK 3, Cairo,
D-Bus and dbus-next, PyWayland, GTK Layer Shell and libhandy typelibs, GStreamer
with base/good plugins, PAM, foot, wlr-randr, brightnessctl, NetworkManager, BlueZ,
UPower, PipeWire, and WirePlumber yourself. Install squeekboard to use the OSK.

The postmarketOS installer uses `apk add --no-cache` with the configured
repositories and includes squeekboard. Package availability depends on your
release and architecture; enable the appropriate official repositories before
running it. Alpine names PyWayland `py3-wayland`:
[Alpine package reference](https://pkgs.alpinelinux.org/package/v3.24/community/aarch64/py3-wayland).
It leaves service configuration to your existing postmarketOS setup. Ensure a
login manager supporting `/usr/share/wayland-sessions`, a session D-Bus,
`XDG_RUNTIME_DIR`, and the desired hardware/audio services are configured.
On systems without systemd-journald, Yui logs to its inherited stdout/stderr.

The session launcher starts DrNaomi on all hardware. Its crash dialogs require
the Python systemd bindings and journal entries from `systemd-coredump`. The
Debian installer supplies the bindings (`python3-systemd`). If DrNaomi keeps
exiting or fails to start, the worker stops trying after 15 launches, including
the initial attempt. Other services continue running.

The launcher also starts EbenEvergarden
when the device tree identifies a Raspberry Pi.

Yui starts a GTK Polkit agent at login. It displays authentication prompts for
system actions that require approval. The Debian and postmarketOS installers
include Polkit and its GObject bindings. For a generic installation, make sure
the system Polkit service and the `Polkit` and `PolkitAgent` 1.0 typelibs are
available to the session.

The desktop entry executes `/usr/local/bin/yuihirasawa-session` without arguments.
This wrapper preserves checkout-path quoting across Debian Xsession, which otherwise
passes quoted Python script arguments as literal filename characters.
The login launcher explicitly selects a Wayland session for LightDM, clears inherited
greeter display addresses before starting Labwc, and starts a session D-Bus when
none is provided. GTK shell clients select the Wayland backend even if Raspberry
Pi OS or an X11 greeter exported `GDK_BACKEND=x11`. After updating an existing
checkout, rerun `sudo /usr/bin/python3 YuiHirasawa/install-session.py` from the
repository root to refresh the registered session, then log out and back in.
Built images register the updated entry automatically.

The desktop taskbar and mobile status bar refresh their network, Bluetooth,
volume, and battery icons every three seconds. Icons show Wi-Fi signal strength
or wired/disconnected state, audio level/mute, and battery level/charging.
Battery status uses UPower's combined system battery, excluding peripherals.

Programs started by the app launchers inherit `YUI_INTERFACE` with the running
interface name (`desktop`, `mobile`, `tv`, or `watch`). For example, running
`tv.py --windowed` sets `YUI_INTERFACE=tv` even when the configured shell is
`desktop`. D-Bus-only activation may use the service manager’s environment.

### TV shell (Nana)

In TV mode, Nana shows a bouncing white “Ranboo” on black after two minutes
of session-wide inactivity. Press a key, click, touch the screen, or move the
pointer to dismiss it. This requires Wayland `ext_idle_notifier_v1` support.
Nana honors compositor idle inhibitors, logind idle locks, and GNOME session
idle inhibitors. When available, it owns `org.freedesktop.ScreenSaver` to
handle apps' `Inhibit` and `UnInhibit` requests.

Nana checks all playing MPRIS players for video using media type metadata
and URL extensions. Paused media, audio, and unidentified streams do not
block the screensaver on their own. Video players that omit this information
should request idle inhibition during playback.

In **Yui Settings → Advanced → Nana → Wordmark**, choose Nana,
LibitinaOS in Inclusive Sans Medium (the default), or custom text in either style.
Select **Save wordmark** and restart Nana to update the header.

To show only apps with usable banners, enable **Yui Settings → Advanced → Nana →
Hide apps without banners** and restart Nana. Local banner overrides count.
The filter is off by default.

Choose **TV** in **Yui Settings → Appearance → Yui mode** and log out and back in.
You can also set `"shell": "tv"` in `~/.config/yui/config.json`. TV mode opens
fullscreen over your Yui wallpaper and uses your preferred clock format.
Press Right from the Home menu to enter the app grid. Use the arrow keys to
choose an app, Enter or Space to open it, and `*` to open its Options menu.
Press Left from the first column or Back to return to the Home menu. Use Up and
Down in that menu to reach Running, Control Center, and Power. In **Running**,
press Right to enter the list of open windows. Press Enter or Select to focus a
window, or hold the button and release to open its options. Selecting Control Center
replaces the grid in the same pane. Press Right to focus its controls or Back to
return to Home, where the grid reappears. Back on Home minimizes the
launcher, and Super brings it back in the YuiHirasawa Labwc session. Press F11 to
toggle fullscreen or run `python3 YuiHirasawa/tv.py --windowed` to preview the layout.

**Super+C** toggles a floating Control Center in the top-right corner, above the
active TV app. On desktop and mobile, it toggles the shell's usual Control Center.

Launch [Forum](../Applications/Production/Yui/Forum/Readme.md) from Nana for a
fullscreen browser with directional navigation and an on-screen keyboard. On
Raspberry Pi, see the [HDMI-CEC setup guide](../Control/CEC/README.md) to use
your TV remote with Nana and Forum.

### Watch shell

Select **Watch** in Yui Settings or set `"shell": "watch"` in
`~/.config/yui/config.json`, then log out and back in. The watch starts with a
clock face. Click **Home**, press the Home key, or middle-click to switch between
the face and the app grid. Turn the scroll wheel over the grid to browse apps,
and click an icon to launch it. To preview the watch in a small window, run
`python3 YuiHirasawa/watch.py --windowed`.

In **Yui Settings → Date & Time → Time format**, choose **12-hour** or
**24-hour** (the default). The desktop taskbar, mobile status bar, and lock screen
update automatically. The preference is stored as `"clock_format": "12h"` or
`"clock_format": "24h"` in `~/.config/yui/config.json`.

Click the desktop taskbar clock to open a date and time pane with a live clock,
the full date, and a calendar. Use the calendar arrows to browse months and
**Today** to return to the current date. Click the clock again, choose **Close**,
or press **Escape** to dismiss the pane. It uses the same time format as the taskbar.

Two independent Velocity flags control seconds. Both default to disabled.
`yuisettings_enable_timedate_seconds` adds a **Show seconds** switch to Time and Date
that saves `clock_show_seconds` (default `false`) in the same file.
`yui_enable_timedate_seconds` lets the panel and lock screen show seconds when
`clock_show_seconds` is `true`, even if the switch is hidden.

Click or tap any of these four buttons to open **Control Center**. It provides
volume and brightness sliders and quick settings tiles for Wi-Fi, Bluetooth,
Sound, and Battery. Choose a backlight next to **Brightness** when more than
one is available. Tap the Sound tile to toggle mute. Hold or right-click a
tile to open its page in Yui Settings. Control Center tries the user install
before the system install. Slider changes apply after a short pause.
When an MPRIS player is playing or paused, a card below **Volume** shows
the track, artist, local cover art when available, and previous, play/pause,
and next controls. Playing sessions take priority over paused ones.
Close the window with **Close** or Escape. Unavailable controls are
disabled or marked unavailable, and failed changes display their error.
Brightness requires a supported Linux backlight and `brightnessctl`; external
monitor DDC/CI is not supported. Wi-Fi uses NetworkManager, audio uses
WirePlumber (`wpctl`), Bluetooth uses BlueZ, and battery status uses UPower.
The Debian installer includes these dependencies. Status reads and control
changes run off the UI thread, and each service can fail independently.
Both desktop and mobile control centers include a **Power** menu with the desktop
launcher's Lock, Suspend, Restart, Power Off, and Kill Shell actions. Suspend,
Restart, and Power Off keep their confirmation dialogs.

The Velocity flag `show_internal_watermark` controls the display of the OS pretty
name, kernel version, Git branch and full commit hash, and
`RIP Nightmare Eclipse` at the bottom right of each desktop, above the bottom panel.
Git information falls back to BuildTool's saved `/etc/libitina-info` metadata
when it cannot be read from the checkout, such as in built images without `.git`.
It defaults to enabled. Run `sudo velocity set show_internal_watermark disabled`
to hide it. Changes take effect within a second.

Run `sudo velocity set yui_rejuv_applaunch enabled` and restart the Yui
session to use the larger desktop launcher. Type in the launcher to filter
installed apps, or search apps and files when Sherlock is enabled. Under
**Yui Settings → Appearance → App launcher**, choose **Grid** or **List**
and turn tracking of frequently used apps on or off. Tracking is on by
default and counts apps opened from the redesigned launcher.

Run `sudo velocity set yui_integrate_sherlock enabled` and restart the Yui
session to start Sherlock and add **Search** before the desktop workspace
button when using the original launcher. Type an app or file name and click
a result to open it, or press Enter to open the first result. The integration
defaults to disabled.

Run `sudo velocity set yui_integrate_openwidgets enabled` and restart the Yui
session to start the OpenWidgets server and add the **OpWidg** taskbar button.
The integration defaults to disabled. The pane uses WebKitGTK 4.1 when opened
and releases it when closed. On Debian, the optional pane runtime is provided
by `gir1.2-webkit2-4.1`. The server uses OpenWidgets' server requirements.

For OpenWidgets repaint glitches, run
`sudo velocity set yui_fix_openwidgets_wv_2026-12 enabled` and reopen the pane.
The workaround adds a padded GTK frame on WebKitGTK 2.54. Use
`enabled_always` to apply it on any WebKitGTK version. It defaults to disabled.

When `shell` is set to `mobile` in `~/.config/yui/config.json`, the YuiHirasawa
Labwc login session uses a temporary copy of the merged `rc.xml` settings with
a rule that opens all windows maximized and without server-side decorations.
The original configuration stays untouched. The copy is removed when Labwc
exits; changing shell mode takes effect at the next login.

Mobile display cutouts and rounded corners can be accommodated with
`mobile_layout` in `~/.config/yui/config.json`. These settings apply **only to the
mobile shell**; desktop layout is unaffected. Merge this example into your config
and restart the shell (or log out and back in):

```json
{
  "shell": "mobile",
  "mobile_layout": {
    "status_bar_height": 24,
    "status_bar_padding_top": 0,
    "status_bar_padding_bottom": 0,
    "status_bar_padding_left": 8,
    "status_bar_padding_right": 8,
    "navigation_bar_height": 36,
    "navigation_bar_osk_height": 25,
    "safe_inset_top": 40,
    "safe_inset_bottom": 12,
    "safe_inset_left": 8,
    "safe_inset_right": 8
  }
}
```

All dimensions are integer **compositor logical pixels**, after output scaling;
convert hardware pixel measurements using your output scale. Tune the example
for your device. `safe_inset_top` leaves an empty strip above the status row, so
set it to at least the bottom edge of a notch or hole punch. Left/right insets
protect both bars, the launcher, and the full-screen control shade. The bottom
inset keeps navigation controls and shade content above rounded corners or a
bottom cutout, including while the keyboard is open. Bar backgrounds and the
launcher wallpaper still extend to the display edges.

Status-bar height describes the content row; top safe inset and vertical status
padding are added to it. Navigation heights exclude the bottom safe inset.
GTK may enlarge bars to fit the theme's minimum control sizes; the compositor
reserves their actual height so maximized applications and the launcher remain
clear of both bars. Side insets apply to shell content, not application windows.
Cutouts are not automatically detected, and the same values apply after rotation.

Omitted options preserve the existing layout: status height `16`, navigation
height `28`, navigation height with the keyboard `25`, and all padding/insets `0`.
Heights accept integers from `16` to `512`; padding/insets accept `0` to `512`.
Invalid individual values in a manually edited config fall back to their defaults.

Open **Display** in `Applications/Production/Yui/YuiSettings/main.py` to configure
monitors using `wlr-randr`. Controls include enabling outputs, resolution and
refresh rate, custom modes (for example `1920x1080@75Hz`), absolute X/Y position,
fractional scale, rotation/reflection, and adaptive sync where supported.
Enable **Custom mode** when entering a mode that the monitor does not advertise.
A blank resolution leaves mode selection to the compositor.

**Refresh displays** loads connected outputs and their saved settings.
**Use current display settings** reads the active layout instead; use **Save and
Apply** afterward to persist it. This also lets you replace a malformed saved
configuration. Settings for disconnected monitors are retained when saving.

The configuration lives in `~/.config/yui/monitors.json`, separate from the shell's
`config.json`. The launcher (`python3 YuiHirasawa/launcher.py`, also used by the
YuiHirasawa login session) supervises a display worker. It applies the saved
configuration at startup, after edits, and when the connected output names change.
Restart an already running Yui session once after upgrading to enable this worker.
Running `main.py` alone does not start the worker.

The worker checks for changes every two seconds, ignores disconnected outputs,
and leaves unconfigured outputs alone. It validates each configuration with
`wlr-randr --dryrun` before applying it and refuses to disable every connected
monitor. Apply results appear in Settings and in
`~/.config/yui/monitors-status.json`. A failed configuration stays saved for editing;
it is attempted again after an edit, a connection change, or a worker restart.

Requires a Wayland compositor with `wlr-output-management` support (such as Labwc)
and a `wlr-randr` version supporting `--json`. The Debian installer installs
`wlr-randr`; an older version without JSON support must be upgraded. Custom modes
and adaptive sync remain subject to compositor and hardware support.

Yui launchers show an error dialog when an application cannot
be started or activated, or when its directly launched process exits abnormally
within ten seconds. The dialog names the application and displays the error or
exit status. Normal exits do not show a dialog. Programs that detach into a
separate process or start through D-Bus cannot have their exit status monitored.
Choose **Try Again in foot** to rerun the application's command in foot and read
its output. Foot stays open after the program exits (`--hold`). This retry runs
the desktop entry's command directly, including for D-Bus activated applications.
Normal launches also run `Exec` directly when available so apps inherit Yui’s
current display and session environment instead of the D-Bus service environment.
Entries without an `Exec` command continue to use D-Bus activation.
The Debian installer includes foot; existing installations need the `foot` package.
The checks require PyGObject (`python3-gi` on Debian).

Right-click an application in the launcher to choose **Open** or **Details**.
Open behaves like a left click. Details opens a selectable debug view with the
desktop ID, desktop file location and contents, command, executable, working
directory, icon, startup WM class, categories, MIME types, terminal/D-Bus flags,
and whether Yui is configured to use software rendering for that app.

In YuiSettings, **Advanced → Software rendering** lets you add and remove exact
desktop IDs, including `.desktop`. Copy the ID from the launcher's Details view.
The list is saved as `software_rendering_apps` in `~/.config/yui/config.json`.
Launchers read it on every launch, including retries in foot, without a
shell restart. Close any existing instance before relaunching the app.

Listed apps receive `LIBGL_ALWAYS_SOFTWARE=1`, `GSK_RENDERER=cairo`, and
`QT_QUICK_BACKEND=software` for Mesa OpenGL, GTK 4, and Qt Quick respectively.
Apps with D-Bus activation use their desktop file's `Exec` command directly so
the process receives these environment variables. Applications using other
rendering engines or ignoring these variables may need their own settings.

Wallpaper is shared by all shell modes. In YuiSettings → Wallpaper,
choose Zohran, Shibuya, or a custom image file. Changes apply within one second;
images fill the screen with a centered crop. Disabling wallpaper uses black.
Unreadable or removed custom images fall back to Zohran.

Desktop mode starts the built-in background-layer utility automatically, with a
surface for each monitor (including hotplugged displays). It can also run alone
with `python3 wallpaper.py` in a Wayland session; avoid running it alongside the
desktop shell. The renderer uses GTK 3, gtk-layer-shell, and GdkPixbuf for scaling and centered
cropping. It loads the Python Cairo foreign-struct converter to prepare wallpapers
at the output's pixel resolution. If the converter is unavailable, it falls back
to a logical-resolution pixbuf. On Debian, install the bridge with
`sudo apt install python3-gi-cairo` and restart Yui to enable the optimized path.

The launcher routes its own logs and inherited stdout/stderr from the shell,
notification daemon, display worker, and session compositor to the systemd
journal through inherited journal stream descriptors. Read or follow them with `journalctl -t yui -b`
or `journalctl -t yui -b -f`. Stdout uses info priority; stderr uses error priority.
Python children run unbuffered so output arrives promptly. The journal connection
is inherited across worker restarts. If the journal cannot be connected, output stays on the original stdout/stderr
and session startup continues. Logging never replaces the session process. Restart the session to
apply this change. Programs that redirect their own output or use D-Bus activation
manage their logs separately.

The lock screen accepts your current Unix account password through PAM, including
letters, digits, punctuation, and Unicode. It opens on a wallpaper with the time
and date. Swipe up to reveal password entry. In the desktop shell, clicking or
pressing Enter/Space also reveals the prompt; typing starts password entry.
Only desktop mode displays the username above the password field. Use **Back**
or Escape to return to the clock and clear the password.

Choose an independent lock screen wallpaper in **Settings → Wallpaper → Lock
screen**, using a bundled wallpaper or a custom image. The `lock_wallpaper`
setting in `~/.config/yui/config.json` accepts `zohran` (default), `shibuya`, or an
absolute image path, independently of the desktop wallpaper toggle.

While the locker is running, the desktop taskbar and mobile navigation bar are
hidden. The mobile status bar stays visible and continues updating, but status-button clicks and pull-down
gestures cannot open the control center. Any open control center closes when
locking, including in desktop mode. Navigation and control-center access return
when the locker exits. The shell observes the locker's session-bus name, so a
shell started while already locked also applies these restrictions.

Type in the masked Password field and
press Enter or **Unlock**. Tap **On-screen keyboard** to request squeekboard via
its session D-Bus interface; the password field remains focused for typing.

To start and supervise squeekboard with the session, turn on **Settings →
Advanced → On-screen keyboard → Squeekboard**, then log out and back in.
Turn the toggle off to disable it for the next session. This controls
`squeekboard_enabled` in `~/.config/yui/config.json`, which defaults to `false`.
Install the `squeekboard` package
first. The compositor must support layer-shell and virtual-keyboard input;
input-method support enables automatic keyboard display on focused text fields.
The keyboard uses its own reserved screen area alongside the lock screen.

The locker remains a layer-shell prototype, not a compositor-enforced session
lock; these changes do not add the Wayland session-lock protocol.

Lille theft protection is available in all shell modes. To show its dedicated
Settings page, run `sudo velocity set enable_lille_config enabled` and reopen
Yui Settings. The flag defaults to disabled and controls page visibility.
Protection settings live in Settings → Lille and in `~/.config/yui/config.json`.
To carry over a previous watermark or Lille page preference, set the corresponding
Velocity flag with `sudo velocity set FLAG enabled` or `disabled`.

```json
{
  "enable_lille": true,
  "lille_location": "the reception desk",
  "lille_ssids": ["Store East", "Store West"],
  "lille_bssids": ["AA:BB:CC:DD:EE:FF"],
  "lille_require_charger": true,
  "lille_delay_seconds": 30,
  "lille_disable_screen": true,
  "lille_persist_trip": false,
  "lille_trip_value": false
}
```

Log out and back in after saving protection settings. All protection settings and identifiers
use the Lille name (`enable_lille` and `lille_location` replace the earlier keys).
SSID names are exact and case-sensitive; BSSID addresses are case-insensitive.
Enter one SSID or BSSID per line in Settings. A match with **any** configured entry
counts as nearby; the device does not have to connect to that access point.

With no SSIDs/BSSIDs, behavior stays charger-only: Lille arms if external power is
connected at shell startup, then trips when all chargers disconnect. The charger
factor toggle applies only when networks are configured. Charger status comes
from Linux `/sys/class/power_supply`, including fully charged batteries.

With network entries, Lille arms after observing a trusted access point. It trips
when **none** of those entries are visible, optionally also requiring the charger
to be disconnected. This works even if Yui started unplugged. A device that has
not yet seen a trusted access point does not trip merely because the first scan
finds none. The trusted observation is retained across worker restarts.

The condition must remain confirmed for `lille_delay_seconds` (0–86400). Seeing a
trusted AP, reconnecting required power, or losing reliable scan/power readings
resets the countdown. Wi-Fi scanning uses NetworkManager's `nmcli`, runs off the
GTK thread, and is attempted about every five seconds. Failed scans, disabled
Wi-Fi, and readings older than fifteen seconds count as unknown, not as absence.
Detection time includes the Wi-Fi scan interval; it is not a precise distance or
GPS geofence. See the [NetworkManager nmcli manual](https://networkmanager.dev/docs/api/latest/nmcli.html).

By default a trip hides Yui windows and notifications, stops its managed on-screen
keyboard, and displays the return message on every monitor. Turn off
`lille_disable_screen` to record a trip without blocking the screen. The runtime
trip and a journal message are still recorded. Reconnecting power or a trusted
network does not clear a completed trip.

Enable `lille_persist_trip` to save `lille_trip_value: true` to the configuration
when tripped. That restores the trip in new sessions and after reboot, even when
power or trusted networks are available. Without persistence a new session resets
the trip. Settings → Lille → Clear saved trip clears the configuration flag;
restart the Yui session to clear an active runtime latch. From another session or
terminal, set `lille_trip_value` to false (and optionally disable Lille) before
restarting. Hiding the Lille settings section does not disable protection.

The tracking/authorities text is a display message. Lille does not implement
tracking or contact authorities, and does not control layer surfaces owned by
unrelated applications. SSIDs/BSSIDs are proximity hints, not authenticated
location evidence.
