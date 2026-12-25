#!/bin/sh
set -eu
cd "$(dirname "$0")"
command -v cec-ctl >/dev/null
/usr/bin/python3 -c 'import evdev'
install -Dm644 main.py "$HOME/.local/share/libitina/cec/main.py"
install -Dm644 libitina-cec.service "$HOME/.config/systemd/user/libitina-cec.service"
systemctl --user daemon-reload
systemctl --user enable libitina-cec.service
systemctl --user restart libitina-cec.service
