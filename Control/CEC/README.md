# Raspberry Pi HDMI-CEC

Enable Anynet+ on Samsung TVs or the equivalent HDMI-CEC option on other TVs.
On Raspberry Pi OS, install `v4l-utils` and `python3-evdev`. The desktop user
needs access to the video and input devices (normally the `video` and `input`
groups). Run `./install.sh` as that user to install or update the user service.

The installer uses sudo to install `/etc/udev/rules.d/70-libitina-cec.rules`
and refresh the HDMI remotes. This lets Labwc see all mapped keys when it
opens each remote. The service itself runs as the desktop user.

The service registers LibitinaOS as a playback device on the first connected
HDMI adapter. A keyboard or controller press requests TV power on and selects
the Pi. Only wake requests are coalesced during typing. Input devices are
monitored without grabbing them or saving keystrokes. The kernel delivers
TV remote presses to the desktop. A button held on a remote that sends CEC
repeats stays down until release. Samsung OK sends only a press and a
release. The service handles that pair directly on the HDMI input device
so Linux does not release Enter early. A ten-second timeout prevents stuck
Enter if the TV loses the release message. Stopping the service restores
kernel handling. Applications decide how to handle long presses and repeats.

Arrows navigate, OK sends Enter, Samsung
Return sends Escape, and Exit sends left Super. The desktop controls what
Super does. Yui’s Labwc session binds Super to the launcher.
Numbers send standard keyboard digits 0–9. The color buttons
follow HDMI-CEC numbering (blue F1, red F2, green F3, yellow F4). Each app
decides what these function keys do.

Run `python3 main.py --activate` to request power and input selection manually.
Use `--device /dev/cec1` to select a specific adapter. Check the service with
`systemctl --user status libitina-cec`. Disable it with
`systemctl --user disable --now libitina-cec`. To restore the original mapping,
also remove `/etc/udev/rules.d/70-libitina-cec.rules` and reboot. TV standby wake requires the TV to keep CEC available in standby.
