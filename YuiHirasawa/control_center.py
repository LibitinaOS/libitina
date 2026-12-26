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

"""Shared status buttons and a compact control center for both shell layouts."""

import threading

from gi.repository import Gdk, GLib, Gtk, GtkLayerShell, Pango

import status_backend as backend
from app_launch import launch_settings
from power_menu import create_power_menu
from lock_state import LockStateMonitor
from shell_widgets import _prepare_launcher_dialog, round_window_corners, slide_panel_from_right, close_animated_panel, open_animated_panel


from velocity import get_choice
from yui_i18n import translator

tr = translator('yuihirasawa')


class StatusControls:
    def __init__(self, parent, size, *, bottom_right=False, top_right=False):
        self.parent, self.size = parent, size
        self.bottom_right = bottom_right
        self.top_right = top_right
        self.buttons = {}
        self.dialog = None
        self._mpris_debug_window = None
        self.body = None
        self.embedded = False
        self.data = {}
        self.busy = False
        self.alive = True
        self.pending = {}
        self.delays = {}
        self.error = ''
        self._syncing = False
        # Stay disabled until the initial bus-name lookup resolves.
        self.locked = True
        self._timer = GLib.timeout_add_seconds(3, self.refresh)
        parent.connect('destroy', self.close)
        self.refresh()
        self._lock_watch = LockStateMonitor(self._set_locked)

    def _set_locked(self, locked):
        self.locked = locked
        for button in self.buttons.values():
            button.set_sensitive(not locked)
        if self.embedded and self.body is not None:
            self.body.set_sensitive(not locked)
        if locked:
            for source in self.delays.values():
                GLib.source_remove(source)
            self.delays.clear()
            self.pending.clear()
            if self._mpris_debug_window is not None:
                self._mpris_debug_window.destroy()
            if self.dialog:
                self.dialog.destroy()

    def button(self, kind):
        button = Gtk.Button()
        button.get_style_context().add_class('system-status-button')
        image = Gtk.Image.new_from_icon_name('image-missing-symbolic', Gtk.IconSize.MENU)
        image.set_pixel_size(self.size)
        button.add(image)
        button.set_tooltip_text(tr('Reading status…'))
        button.connect('clicked', self.show)
        button.set_sensitive(not self.locked)
        self.buttons[kind] = button
        self._update_buttons()
        return button

    def _update_buttons(self):
        for kind, button in self.buttons.items():
            state = self.data.get(kind)
            if state:
                button.get_child().set_from_icon_name(state['icon'], Gtk.IconSize.MENU)
                button.get_child().set_pixel_size(self.size)
                button.set_tooltip_text(state['text'])

    def refresh(self):
        if not self.alive:
            return False
        if self.top_right and self.dialog is None:
            return True
        if self.busy:
            return True
        self.busy = True
        pending, self.pending = self.pending, {}

        player = self.data.get('media', {}).get('name', '') if self.body is not None else None

        def work():
            errors = []
            for operation in pending.values():
                try:
                    operation()
                except Exception as exc:
                    errors.append(str(exc))
            data = backend.snapshot(player)
            GLib.idle_add(done, data, '\n'.join(errors))

        def done(data, error):
            if not self.alive:
                return False
            self.busy = False
            self.data = data
            if pending:
                self.error = error
            self._update_buttons()
            if self.body is not None:
                if not self._built:
                    self._build()
                self._sync()
            # The panel may have opened during a status-only refresh.
            if self.pending or (player is None and self.body is not None):
                self.refresh()
            return False

        threading.Thread(target=work, daemon=True).start()
        return True

    def change(self, key, operation, debounce=False):
        if self._syncing or self.locked:
            return
        if key in self.delays:
            GLib.source_remove(self.delays.pop(key))
        def commit():
            self.delays.pop(key, None)
            self.pending[key] = operation
            self.refresh()
            return False
        if debounce:
            self.delays[key] = GLib.timeout_add(200, commit)
        else:
            commit()

    def show(self, *_):
        if self.locked:
            return
        if self.dialog:
            if self.bottom_right:
                open_animated_panel(self.dialog)
            else:
                self.dialog.show_all()
                self.dialog.present()
            return
        self._create_dialog()
        self.dialog.show_all()
        self.refresh()
        self.dialog.present()

    def toggle(self):
        if self.dialog and self.dialog.get_visible():
            self._dismiss_dialog()
        else:
            self.show()

    def _create_dialog(self):
        # Match the launcher's plain window: Gtk.Dialog adds theme-owned content
        # and action backgrounds that can cover the rounded window corners.
        self.dialog = Gtk.Window(title=tr('Control Center'), transient_for=self.parent,
                                 destroy_with_parent=True)
        self.dialog.set_decorated(False)
        self.dialog.connect('destroy', self._dialog_closed)
        self.dialog.connect('key-press-event', self._key)
        self.dialog.connect('delete-event', self._dismiss_dialog)
        _prepare_launcher_dialog(self.dialog, self.parent, 'yui-control-center',
                                 force_layer=self.top_right)
        if self.bottom_right:
            round_window_corners(self.dialog)
            GtkLayerShell.set_anchor(self.dialog, GtkLayerShell.Edge.RIGHT, True)
            GtkLayerShell.set_anchor(self.dialog, GtkLayerShell.Edge.BOTTOM, True)
            # The taskbar's exclusive zone already reserves the space below us.
            GtkLayerShell.set_margin(self.dialog, GtkLayerShell.Edge.RIGHT, 8)
            GtkLayerShell.set_margin(self.dialog, GtkLayerShell.Edge.BOTTOM, 8)
        if self.top_right:
            round_window_corners(self.dialog)
            if GtkLayerShell.is_layer_window(self.dialog):
                for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.RIGHT):
                    GtkLayerShell.set_anchor(self.dialog, edge, True)
                    GtkLayerShell.set_margin(self.dialog, edge, 16)
            else:
                self.dialog.set_keep_above(True)
        width, height = 400, 480
        if self.parent.get_window():
            geometry = self.parent.get_display().get_monitor_at_window(self.parent.get_window()).get_geometry()
            width, height = min(width, geometry.width), min(height, geometry.height)
            if self.top_right and not GtkLayerShell.is_layer_window(self.dialog):
                self.dialog.move(geometry.x + max(0, geometry.width - width - 16), geometry.y + 16)
        self.dialog.set_default_size(width, height)
        self.dialog.set_size_request(width, height)
        self._style_panel()
        scroller = self._create_controls()
        contents = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        contents.pack_start(scroller, True, True, 0)
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.set_border_width(10)
        power = Gtk.MenuButton(label=tr('Power'))
        power.set_tooltip_text(tr('Power options'))
        power.set_popup(create_power_menu(self.dialog, self._dismiss_dialog))
        footer.pack_start(power, False, False, 0)
        close = Gtk.Button(label=tr('Close'), halign=Gtk.Align.END)
        close.connect('clicked', self._dismiss_dialog)
        footer.pack_end(close, False, False, 0)
        contents.pack_end(footer, False, False, 0)
        self.dialog.add(contents)
        if self.bottom_right:
            slide_panel_from_right(self.dialog)

    def embed(self):
        self.embedded = True
        return self._create_controls()

    def _create_controls(self):
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=10)
        self.body.set_sensitive(not self.locked)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.body)
        self.body.set_focus_vadjustment(scroller.get_vadjustment())
        self._built = False
        if self.data:
            self._build()
            self._sync()
        return scroller

    def _dismiss_dialog(self, *_args):
        if self.dialog is not None:
            if self.bottom_right:
                close_animated_panel(self.dialog, destroy=True)
            else:
                self.dialog.destroy()
        return True

    def _key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape or (self.top_right and event.keyval in (Gdk.KEY_Back, Gdk.KEY_BackSpace)):
            self._dismiss_dialog()
            return True
        return False

    def _dialog_closed(self, *_):
        self.dialog = None
        self.body = None
        # Keep already requested adjustments, even if the window is closed.

    def _style_panel(self):
        self.dialog.get_style_context().add_class('yui-quick-settings')
        provider = Gtk.CssProvider()
        provider.load_from_data(b"""
            .yui-quick-settings .yui-quick-title {
                font-size: 1.35em;
            }
            .yui-quick-settings .yui-quick-tile,
            .yui-quick-settings .yui-quick-levels {
                background-image: none;
                background-color: mix(@theme_bg_color, @theme_fg_color, 0.05);
                border: 1px solid @borders;
                border-radius: 8px;
                padding: 8px 10px;
            }
            .yui-quick-settings .yui-quick-tile:hover {
                border-color: @theme_fg_color;
            }
            .yui-quick-settings .yui-quick-tile:checked {
                background-color: mix(@theme_bg_color, @theme_selected_bg_color, 0.20);
                border-color: @theme_selected_bg_color;
            }
            .yui-quick-settings .yui-quick-tile:checked image {
                color: mix(@theme_selected_bg_color, @theme_fg_color, 0.48);
            }
            .yui-quick-settings .yui-quick-tile:focus {
                outline: 1px solid @theme_fg_color;
                outline-offset: -4px;
            }
            .yui-quick-settings .yui-quick-tile:disabled {
                opacity: 0.70;
                border-color: @borders;
            }
            .yui-quick-settings .yui-quick-levels scale trough,
            .yui-quick-settings .yui-quick-levels scale highlight {
                min-height: 8px;
                border-radius: 4px;
            }
            .yui-quick-settings .yui-quick-levels scale slider {
                margin: -4px;
            }
        """)
        screen = self.dialog.get_screen()
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.dialog.connect('destroy', lambda *_: Gtk.StyleContext.remove_provider_for_screen(screen, provider))

    def _label(self, text, *classes):
        widget = Gtk.Label(label=text, xalign=0, wrap=True)
        widget.set_max_width_chars(36)
        for style in classes:
            widget.get_style_context().add_class(style)
        self.body.pack_start(widget, False, False, 0)
        return widget

    def _tile(self, key, title, icon, column, row, section, operation=None):
        content = Gtk.Box(spacing=8)
        image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
        image.set_pixel_size(20)
        content.pack_start(image, False, False, 0)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        heading = Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        heading.get_style_context().add_class('heading')
        labels.pack_start(heading, False, False, 0)
        detail = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        detail.get_style_context().add_class('dim-label')
        labels.pack_start(detail, False, False, 0)
        content.pack_start(labels, True, True, 0)

        if operation:
            tile = Gtk.ToggleButton()
            tile.add(content)
            tile.get_accessible().set_name(title)

            def toggled(button):
                if not self._syncing:
                    active = button.get_active()
                    self._set_tile_detail(key, tr('On') if active else tr('Off'), icon)
                    self.change(key, lambda: operation(active))

            tile.connect('toggled', toggled)
        else:
            tile = Gtk.Frame()
            tile.set_shadow_type(Gtk.ShadowType.NONE)
            tile.set_can_focus(True)
            tile.add(content)
        tile.set_size_request(-1, 62)
        tile.get_style_context().add_class('yui-quick-tile')
        target = Gtk.EventBox(visible_window=False)
        target.add(tile)
        self.tiles.attach(target, column, row, 1, 1)
        self._add_tile_shortcuts(target, tile, section)
        self.tile_details[key] = (tile, image, detail)
        return tile

    def _add_tile_shortcuts(self, target, tile, section):
        def pressed(gesture, *_):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            GLib.idle_add(self._open_settings, section)

        long_press = Gtk.GestureLongPress.new(target)
        long_press.set_button(Gdk.BUTTON_PRIMARY)
        long_press.set_touch_only(False)
        long_press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        long_press.connect('pressed', pressed)
        right_click = Gtk.GestureMultiPress.new(target)
        right_click.set_button(Gdk.BUTTON_SECONDARY)
        right_click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        right_click.connect('pressed', pressed)
        self.tile_gestures.extend((long_press, right_click))

        def open_from_keyboard(_tile):
            self._open_settings(section)
            return True

        tile.connect('popup-menu', open_from_keyboard)

    def _open_settings(self, section):
        if self.locked or self.body is None:
            return GLib.SOURCE_REMOVE

        def failed(detail):
            if self.alive and not self.locked:
                self.error = tr('Could not open Yui Settings.') + ' ' + detail
                if self.body is None:
                    self.show()
                if self.body is not None and self._built:
                    self._sync()

        if launch_settings(section, failed):
            self._dismiss_dialog()
        return GLib.SOURCE_REMOVE

    def _set_tile_detail(self, key, text, icon):
        tile, image, detail = self.tile_details[key]
        image.set_from_icon_name(icon, Gtk.IconSize.BUTTON)
        detail.set_text(text)
        tile.get_parent().set_tooltip_text(text + '\n' + tr('Hold or right-click to open Settings'))
        if isinstance(tile, Gtk.ToggleButton):
            tile.get_accessible().set_description(text)

    def _level_label(self, text):
        label = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        label.get_style_context().add_class('heading')
        return label

    def _scale(self, text, icon, minimum, callback):
        row = Gtk.Box(spacing=6)
        image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
        row.pack_start(image, False, False, 0)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, minimum, 100, 1)
        scale.set_digits(0)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.get_accessible().set_name(text)
        scale.connect('format-value', lambda _widget, value: f'{value:.0f}%')
        scale.connect('value-changed', lambda widget: callback(round(widget.get_value())))
        row.pack_start(scale, True, True, 0)
        return row, scale

    def _build_brightness(self):
        title = self._level_label(tr('Brightness'))
        self.brightness_picker = Gtk.ComboBoxText()
        self.brightness_picker.get_accessible().set_name(tr('Backlight device'))
        for renderer in self.brightness_picker.get_cells():
            renderer.set_property('ellipsize', Pango.EllipsizeMode.END)
        self.brightness_picker.set_no_show_all(True)
        self.brightness_picker.connect('changed', self._select_backlight)
        header = Gtk.Box(spacing=8)
        header.pack_start(title, False, False, 0)
        header.pack_end(self.brightness_picker, True, True, 0)
        self.levels.pack_start(header, False, False, 0)
        self.brightness_stack = Gtk.Stack()
        unavailable = Gtk.Label(label=tr('Brightness control unavailable'), xalign=0, wrap=True)
        unavailable.get_style_context().add_class('dim-label')
        self.brightness_stack.add_named(unavailable, 'unavailable')
        self.levels.pack_start(self.brightness_stack, False, False, 0)
        self.brightness = {}

    def _select_backlight(self, picker):
        name = picker.get_active_id()
        self.brightness_stack.set_visible_child_name(f'device:{name}' if name else 'unavailable')

    def _sync_brightness(self):
        devices = {device['name']: device['percent']
                   for device in self.data.get('brightness', {}).get('devices', [])}
        if list(devices) != list(self.brightness):
            selected = self.brightness_picker.get_active_id()
            for name in self.brightness.keys() - devices.keys():
                self.brightness.pop(name).get_parent().destroy()
            for name in devices.keys() - self.brightness.keys():
                row, self.brightness[name] = self._scale(
                    tr('Brightness') + ' · ' + name, 'display-brightness-symbolic', 1,
                    lambda value, name=name: self.change(
                        'brightness:' + name, lambda: backend.services.set_brightness(name, value), True))
                self.brightness_stack.add_named(row, f'device:{name}')
                row.show_all()
            self.brightness = {name: self.brightness[name] for name in devices}
            self.brightness_picker.remove_all()
            for name in devices:
                self.brightness_picker.append(name, name)
            if selected in devices:
                self.brightness_picker.set_active_id(selected)
            else:
                self.brightness_picker.set_active(0 if devices else -1)
            self._select_backlight(self.brightness_picker)
            self.brightness_picker.set_visible(len(devices) > 1)
        for name, percent in devices.items():
            widget = self.brightness[name]
            key = 'brightness:' + name
            if key not in self.pending and key not in self.delays and not widget.has_focus():
                widget.set_value(percent)

    def _build_media(self):
        self.media = Gtk.EventBox(visible_window=False)
        content = Gtk.Box(spacing=6)
        content.get_style_context().add_class('yui-quick-levels')
        self.media.add(content)
        self.body.pack_start(self.media, False, False, 0)
        self._media_context = Gtk.GestureMultiPress.new(self.media)
        self._media_context.set_button(Gdk.BUTTON_SECONDARY)
        self._media_context.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._media_context.connect('pressed', self._open_mpris_debug)
        self.cover = Gtk.Image(width_request=42, height_request=42)
        content.pack_start(self.cover, False, False, 0)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self.media_title = self._level_label('')
        self.media_artist = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.media_artist.get_style_context().add_class('dim-label')
        for label in (self.media_title, self.media_artist):
            label.set_single_line_mode(True)
            label.set_max_width_chars(12)
            labels.pack_start(label, False, False, 0)
        content.pack_start(labels, True, True, 0)
        self.media_buttons = {}
        for method in ('Previous', 'PlayPause', 'Next'):
            button = Gtk.Button(relief=Gtk.ReliefStyle.NONE)
            button.set_image(Gtk.Image())
            button.connect('clicked', self._media_clicked, method)
            content.pack_start(button, False, False, 0)
            self.media_buttons[method] = button
        self.media.show_all()
        self.media.set_no_show_all(True)

    def _open_mpris_debug(self, gesture, *_):
        if self.locked or get_choice('yui_debug_mpris') != 'enabled':
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        if self._mpris_debug_window is not None:
            self._mpris_debug_window.present()
            return

        # A regular toplevel lets the window manager size and decorate it.
        window = Gtk.Window(title=tr('MPRIS Debug'))
        window.set_default_size(720, 520)
        self._mpris_debug_window = window

        scroller = Gtk.ScrolledWindow()
        view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        view.set_left_margin(12)
        view.set_right_margin(12)
        view.set_top_margin(12)
        view.set_bottom_margin(12)
        buffer = view.get_buffer()
        last_text = tr('Reading MPRIS players…')
        buffer.set_text(last_text)
        scroller.add(view)
        window.add(scroller)

        busy = False

        def refresh():
            nonlocal busy
            if not busy:
                busy = True
                threading.Thread(target=read, daemon=True).start()
            return True

        def read():
            GLib.idle_add(update, backend.mpris_debug_text())

        def update(text):
            nonlocal busy, last_text
            busy = False
            if self._mpris_debug_window is window and text != last_text:
                buffer.set_text(text)
                last_text = text
            return False

        def closed(*_):
            GLib.source_remove(timer)
            self._mpris_debug_window = None

        timer = GLib.timeout_add(1000, refresh)
        window.connect('destroy', closed)
        # Release the overlay's keyboard focus before presenting the inspector.
        if self.dialog is not None and GtkLayerShell.is_layer_window(self.dialog):
            self.dialog.destroy()
        window.show_all()
        window.present()
        refresh()

    def _media_clicked(self, button, method):
        name = self.data.get('media', {}).get('name')
        if name and button.get_sensitive():
            self.change('media', lambda: backend.media_command(name, method))

    def _sync_media(self):
        state = self.data.get('media', {})
        active = bool(state.get('name'))
        debug_enabled = get_choice('yui_debug_mpris') == 'enabled'
        self.media.set_visible(active or debug_enabled)
        self.cover.set_visible(active)
        for button in self.media_buttons.values():
            button.set_visible(active)
        if not active:
            self.media_title.set_text(tr('MPRIS'))
            self.media_artist.hide()
            self.media.set_tooltip_text(tr('Right-click to inspect MPRIS players'))
            return
        self.media_title.set_text(state['title'])
        self.media_artist.set_text(state['artist'])
        self.media_artist.set_visible(bool(state['artist']))
        self.media.set_tooltip_text(' — '.join(filter(None, (state['title'], state['artist']))))
        if state.get('art'):
            self.cover.set_from_pixbuf(state['art'])
        else:
            self.cover.set_from_icon_name('audio-x-generic-symbolic', Gtk.IconSize.DND)
        action = 'Pause' if state['playing'] else 'Play'
        controls = (
            ('Previous', tr('Previous track'), 'skip-backward', 'CanGoPrevious'),
            ('PlayPause', tr(action), 'playback-pause' if state['playing'] else 'playback-start', 'Can' + action),
            ('Next', tr('Next track'), 'skip-forward', 'CanGoNext'),
        )
        for method, title, icon, capability in controls:
            button = self.media_buttons[method]
            button.get_image().set_from_icon_name(f'media-{icon}-symbolic', Gtk.IconSize.BUTTON)
            button.get_accessible().set_name(title)
            button.set_tooltip_text(title)
            button.set_sensitive(state.get(capability, False))

    def _build(self):
        self.levels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.levels.get_style_context().add_class('yui-quick-levels')
        self.body.pack_start(self.levels, False, False, 0)
        self._build_brightness()
        self.levels.pack_start(self._level_label(tr('Volume')), False, False, 0)
        row, self.volume = self._scale(tr('Volume'), 'audio-volume-medium-symbolic', 0, lambda value:
                                      self.change('volume', lambda: backend.set_volume(value), True))
        self.levels.pack_start(row, False, False, 0)

        self._build_media()
        self.tiles = Gtk.Grid(column_homogeneous=True, column_spacing=8, row_spacing=8)
        self.body.pack_start(self.tiles, False, False, 0)
        self.tile_details = {}
        self.tile_gestures = []
        self.wifi = self._tile('wifi', tr('Wi-Fi'), 'network-wireless-symbolic', 0, 0, 'wifi', backend.set_wifi)
        self.bluetooth = self._tile('bluetooth', 'Bluetooth', 'bluetooth-active-symbolic', 1, 0, 'bluetooth',
                                   lambda active: backend.set_bluetooth(
                                       self.data.get('bt', {}).get('adapters', []), active))
        self.mute = self._tile('mute', tr('Sound'), 'audio-volume-muted-symbolic', 0, 1, 'audio', backend.set_muted)
        self._tile('battery', tr('Battery'), 'battery-missing-symbolic', 1, 1, 'power')
        self.network_label = self._label('', 'dim-label')
        self.status = self._label('', 'dim-label')
        self.network_label.set_no_show_all(True)
        self.status.set_no_show_all(True)
        self._built = True
        self.body.show_all()

    def _sync_toggle(self, key, widget, active, supported, detail, icon):
        widget.set_sensitive(supported)
        if key in self.pending or key in self.delays:
            return
        widget.set_active(supported and active)
        self._set_tile_detail(key, detail if supported else tr('Unavailable'), icon)

    def _sync(self):
        self._syncing = True
        try:
            audio = self.data.get('audio', {})
            network = self.data.get('network', {})
            bluetooth = self.data.get('bt', {})
            battery = self.data.get('pwr', {})
            self.volume.set_sensitive('volume' in audio)
            if ('volume' in audio and 'volume' not in self.pending and 'volume' not in self.delays
                    and not self.volume.has_focus()):
                self.volume.set_value(audio['volume'])
            muted = audio.get('muted', False)
            self._sync_toggle('mute', self.mute, muted, 'muted' in audio,
                              tr('Muted') if muted else tr('Sound on'),
                              'audio-volume-muted-symbolic' if muted else 'audio-volume-high-symbolic')
            wifi_on = network.get('wifi', False)
            network_icon = network.get('icon', 'network-wireless-symbolic')
            other_connection = network_icon in ('network-wired-symbolic', 'network-transmit-receive-symbolic')
            wifi_detail = network.get('text', tr('On')) if not other_connection else tr('On')
            self._sync_toggle('wifi', self.wifi, wifi_on, 'wifi' in network and network.get('wireless', False),
                              wifi_detail if wifi_on else tr('Off'),
                              network_icon if network_icon.startswith('network-wireless') else 'network-wireless-symbolic')
            bt_on = bluetooth.get('powered', False)
            bt_detail = bluetooth.get('detail', tr('On'))
            self._sync_toggle('bluetooth', self.bluetooth, bt_on,
                              'powered' in bluetooth and bool(bluetooth.get('adapters')),
                              bt_detail if bt_on else tr('Off'),
                              bluetooth.get('icon', 'bluetooth-active-symbolic'))
            self._set_tile_detail('battery', tr('Unavailable') if battery.get('error') else battery.get('text', tr('Unavailable')),
                                  battery.get('icon', 'battery-missing-symbolic'))
            self._sync_brightness()
            self._sync_media()
            self.network_label.set_text(network.get('text', '') if other_connection else '')
            self.network_label.set_visible(bool(self.network_label.get_text()))
            errors = [state['text'] for state in self.data.values() if state.get('error')]
            self.status.set_text(self.error or '\n'.join(errors))
            self.status.set_visible(bool(self.status.get_text()))
        finally:
            self._syncing = False

    def close(self, *_):
        self.alive = False
        self._lock_watch.close()
        GLib.source_remove(self._timer)
        for source in self.delays.values():
            GLib.source_remove(source)
        self.delays.clear()
        if self._mpris_debug_window is not None:
            self._mpris_debug_window.destroy()
        if self.dialog:
            self.dialog.destroy()
