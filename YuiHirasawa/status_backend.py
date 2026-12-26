# YuiHirasawa - the LibitinaOS graphical shell.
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

"""Quick-control snapshots and icon selection, independent of GTK."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
from pprint import pformat
import re

from yui_i18n import translator

tr = translator('yuihirasawa')


# Share the Settings adapters without importing its GTK pages or changing sys.path.
_backend_path = (Path(__file__).resolve().parents[1] /
                 'Applications/Production/Yui/YuiSettings/system_backend.py')
_spec = importlib.util.spec_from_file_location('yui_service_backend', _backend_path)
services = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(services)


def network_state():
    rows = services.nm_rows('DEVICE,TYPE,STATE,CONNECTION', 'device', 'status')
    radio = services.nm('radio', 'wifi') == 'enabled'
    wireless = any(row[1] == 'wifi' for row in rows)
    connected = [row for row in rows if row[2] == 'connected' and row[1] != 'loopback']
    wired = next((row for row in connected if row[1] == 'ethernet'), None)
    wifi = next((row for row in connected if row[1] == 'wifi'), None)
    if wired:
        return dict(icon='network-wired-symbolic', text=tr('Connected: {name}').format(name=wired[3]), wifi=radio, wireless=wireless)
    if wifi:
        access_points = services.nm_rows('IN-USE,SIGNAL', 'device', 'wifi', 'list',
                                       'ifname', wifi[0], '--rescan', 'no')
        signal = next((int(row[1]) for row in access_points if row[0] == '*'), 0)
        level = 'excellent' if signal >= 80 else 'good' if signal >= 55 else 'ok' if signal >= 30 else 'weak'
        return dict(icon=f'network-wireless-signal-{level}-symbolic', text=f'{wifi[3]} · {signal}%', wifi=radio, wireless=wireless)
    if connected:
        return dict(icon='network-transmit-receive-symbolic', text=tr('Connected: {name}').format(name=connected[0][3]), wifi=radio, wireless=wireless)
    return dict(icon='network-offline-symbolic', text=tr('Disconnected') if radio else tr('Wi-Fi off'), wifi=radio, wireless=wireless)


def audio_state():
    output = services.run('wpctl', 'get-volume', '@DEFAULT_AUDIO_SINK@', timeout=5)
    match = re.search(r'Volume:\s+([0-9.]+)', output)
    if not match:
        raise ValueError(tr('Could not read the default output volume.'))
    volume = round(float(match[1]) * 100)
    muted = '[MUTED]' in output
    level = 'muted' if muted or volume == 0 else 'low' if volume < 34 else 'medium' if volume < 67 else 'high'
    return dict(icon=f'audio-volume-{level}-symbolic', text=(tr('Muted') + ' · ' if muted else '') + f'{volume}%', volume=volume, muted=muted)


def battery_state():
    # UPower's display device aggregates system batteries and excludes peripherals.
    props = services.dbus_call('org.freedesktop.UPower', '/org/freedesktop/UPower/devices/DisplayDevice',
                               'org.freedesktop.DBus.Properties', 'GetAll', '(s)',
                               ('org.freedesktop.UPower.Device',))[0]
    if not props.get('IsPresent'):
        return dict(icon='battery-missing-symbolic', text=tr('No system battery'))
    percent = max(0, min(100, round(props.get('Percentage', 0))))
    state = props.get('State', 0)
    level = 'empty' if percent < 10 else 'caution' if percent < 20 else 'low' if percent < 40 else 'good' if percent < 80 else 'full'
    charging = state in (1, 5)
    suffix = '-charging' if charging else ''
    icon = 'battery-full-charged-symbolic' if state == 4 else f'battery-{level}{suffix}-symbolic'
    description = tr('Charging') if charging else tr('Fully charged') if state == 4 else tr('Discharging') if state == 2 else tr('Battery')
    return dict(icon=icon, text=f'{description} · {percent}%')


def bluetooth_state():
    objects = services.dbus_call('org.bluez', '/', 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')[0]
    adapters = [(path, item['org.bluez.Adapter1']) for path, item in objects.items() if 'org.bluez.Adapter1' in item]
    powered = any(props.get('Powered') for _, props in adapters)
    connected = sum(bool(item.get('org.bluez.Device1', {}).get('Connected')) for item in objects.values())
    detail = tr('{count} connected').format(count=connected) if powered else tr('Bluetooth off')
    return dict(icon='bluetooth-active-symbolic' if powered else 'bluetooth-disabled-symbolic',
                text='Bluetooth · ' + detail if powered else detail, detail=detail,
                powered=powered, adapters=[path for path, _ in adapters])


MPRIS_PREFIX = 'org.mpris.MediaPlayer2.'
MPRIS_PATH = '/org/mpris/MediaPlayer2'
MPRIS_PLAYER = MPRIS_PREFIX + 'Player'


def _session_call(name, path, interface, method, *args):
    from gi.repository import Gio, GLib
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        return bus.call_sync(name, path, interface, method,
                             GLib.Variant('(s)', args) if args else None, None,
                             Gio.DBusCallFlags.NO_AUTO_START, 750, None).unpack()
    except GLib.Error as exc:
        raise RuntimeError(exc.message) from exc


def _cover_art(uri):
    if not uri.startswith('file:///'):
        return None
    from gi.repository import GdkPixbuf, GLib
    try:
        filename, _ = GLib.filename_from_uri(uri)
        if Path(filename).is_file():
            return GdkPixbuf.Pixbuf.new_from_file_at_scale(filename, 42, 42, True)
    except (GLib.Error, OSError, ValueError):
        pass
    return None


def _mpris_names():
    names = _session_call('org.freedesktop.DBus', '/org/freedesktop/DBus',
                          'org.freedesktop.DBus', 'ListNames')[0]
    return [name for name in names if name.startswith(MPRIS_PREFIX)]


def _mpris_properties(name, interface):
    return _session_call(name, MPRIS_PATH, 'org.freedesktop.DBus.Properties',
                         'GetAll', interface)[0]


def mpris_debug_text():
    try:
        players = sorted(_mpris_names())
    except RuntimeError as exc:
        return tr('Could not list MPRIS players: {error}').format(error=exc)
    if not players:
        return tr('No MPRIS players found.')

    def describe(name):
        sections = [name]
        for interface in (MPRIS_PREFIX.rstrip('.'), MPRIS_PLAYER,
                          MPRIS_PREFIX + 'TrackList', MPRIS_PREFIX + 'Playlists'):
            try:
                properties = _mpris_properties(name, interface)
                details = pformat(properties, width=100)
            except RuntimeError as exc:
                details = str(exc)
            sections.append(f'{interface}\n{details}')
        return '\n\n'.join(sections)

    with ThreadPoolExecutor(max_workers=min(8, len(players))) as pool:
        return '\n\n'.join(pool.map(describe, players))


def media_state(preferred=''):
    try:
        players = _mpris_names()
    except RuntimeError:
        return {}
    # Keep the current player after pausing, unless another one is playing.
    selected = None
    for name in sorted(players, key=lambda item: (item != preferred, item)):
        try:
            props = _mpris_properties(name, MPRIS_PLAYER)
        except RuntimeError:
            continue  # A player can exit between discovery and GetAll.
        status = props.get('PlaybackStatus')
        if status == 'Playing' or (status == 'Paused' and not selected):
            selected = name, props
            if status == 'Playing':
                break
    if not selected:
        return {}
    name, props = selected
    metadata = props.get('Metadata', {})
    artists = metadata.get('xesam:artist', [])
    artist = artists if isinstance(artists, str) else ', '.join(artists)
    app = name.removeprefix(MPRIS_PREFIX).split('.')[0]
    state = dict(name=name, playing=props['PlaybackStatus'] == 'Playing',
                 title=metadata.get('xesam:title') or app,
                 artist=artist or metadata.get('xesam:album') or (app if metadata.get('xesam:title') else ''),
                 art=_cover_art(metadata.get('mpris:artUrl', '')))
    for key in ('CanGoPrevious', 'CanGoNext', 'CanPlay', 'CanPause'):
        state[key] = props.get('CanControl', True) and props.get(key, False)
    return state


def media_command(name, method):
    _session_call(name, MPRIS_PATH, MPRIS_PLAYER, method)


def snapshot(media_player=None):
    readers = {'network': network_state, 'audio': audio_state, 'pwr': battery_state,
               'bt': bluetooth_state, 'brightness': lambda: dict(devices=services.backlights())}
    if media_player is not None:
        readers['media'] = lambda: media_state(media_player)
    fallbacks = {'network': 'network-offline-symbolic', 'audio': 'audio-volume-muted-symbolic',
                 'pwr': 'battery-missing-symbolic', 'bt': 'bluetooth-disabled-symbolic'}
    def read(item):
        name, reader = item
        try:
            return name, reader()
        except Exception as exc:
            return name, dict(icon=fallbacks.get(name, ''), text=tr('Unavailable: {error}').format(error=exc), error=str(exc))
    with ThreadPoolExecutor(max_workers=len(readers)) as pool:
        return dict(pool.map(read, readers.items()))


def set_volume(percent):
    percent = max(0, min(100, int(percent)))
    services.run('wpctl', 'set-volume', '@DEFAULT_AUDIO_SINK@', f'{percent}%', timeout=5)


def set_muted(muted):
    services.run('wpctl', 'set-mute', '@DEFAULT_AUDIO_SINK@', '1' if muted else '0', timeout=5)


def set_wifi(enabled):
    services.nm('radio', 'wifi', 'on' if enabled else 'off')


def set_bluetooth(paths, enabled):
    from gi.repository import GLib
    for path in paths:
        services.dbus_call('org.bluez', path, 'org.freedesktop.DBus.Properties', 'Set',
                          '(ssv)', ('org.bluez.Adapter1', 'Powered', GLib.Variant('b', enabled)))
