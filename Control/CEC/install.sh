#!/bin/sh
set -eu
cd "$(dirname "$0")"
command -v cec-ctl >/dev/null
/usr/bin/python3 -c 'import evdev'
# Apply mappings before Labwc opens the HDMI remote, including on reboot.
rule=/etc/udev/rules.d/70-libitina-cec.rules
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
/usr/bin/python3 main.py --udev-rule > "$tmp"
if ! cmp -s "$tmp" "$rule"; then
    sudo install -m644 "$tmp" "$rule"
    sudo udevadm control --reload-rules
    for event in /sys/class/input/event*; do
        case "$(cat "$event/device/name" 2>/dev/null)" in
            vc4-hdmi-[0-9])
                sudo udevadm trigger --settle --action=remove "$event"
                sudo udevadm trigger --settle --action=add "$event"
                ;;
        esac
    done
fi
install -Dm644 main.py "$HOME/.local/share/libitina/cec/main.py"
install -Dm644 libitina-cec.service "$HOME/.config/systemd/user/libitina-cec.service"
systemctl --user daemon-reload
systemctl --user enable libitina-cec.service
systemctl --user restart libitina-cec.service
