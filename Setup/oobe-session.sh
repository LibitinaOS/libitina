#!/bin/sh
# LibitinaOS Setup - first-boot setup and provisioning.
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

# Only the temporary account may enter the first-boot session.
set -eu
[ "$(id -un)" = defaultuser0 ] || exit 1
export XDG_SESSION_TYPE=wayland
export XDG_CURRENT_DESKTOP=labwc
export GDK_BACKEND=wayland
# Only a newly finished wizard may request provisioning after a failed attempt.
rm -f "$HOME/.config/os-setup/setup.json"
# --session ties compositor lifetime to the wizard and its background.
labwc --config /usr/share/libitina/Setup/labwc \
    --session '/bin/sh /usr/share/libitina/Setup/oobe-client.sh'
if [ -f "$HOME/.config/os-setup/setup.json" ]; then
    sudo -n /usr/bin/systemctl start --no-block libitina-setup.service
fi
