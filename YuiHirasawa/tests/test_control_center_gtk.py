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

"""Opt-in real GTK layout/animation checks (YUI_RUN_GTK_TESTS=1).

Only the Wayland positioning API and hardware backend are stubbed. All widget
allocation, drawing, frame-clock transitions and control signals use real GTK.
"""

import ast
from datetime import datetime
import os
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(os.environ.get('YUI_RUN_GTK_TESTS') == '1', 'requires a GTK display')
class ControlCenterGtkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import gi
        gi.require_version('Gtk', '3.0')
        gi.require_version('Gdk', '3.0')
        from gi.repository import Gdk, Gio, GLib, Gtk
        cls.Gtk, cls.GLib = Gtk, GLib
        Gtk.init([])
        Gtk.Settings.get_default().set_property('gtk-enable-animations', True)
        root = Path(__file__).resolve().parents[1]
        tree = ast.parse((root / 'shell_widgets.py').read_text())
        helpers = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                   and node.name in {'round_window_corners', 'animate_window_from_edge',
                                     'slide_panel_from_right', 'open_animated_panel', 'close_animated_panel'}]
        namespace = {'tr': str, 'Gtk': Gtk, 'GLib': GLib, 'GtkLayerShell': Mock()}
        slides = ast.parse((root / 'panel_animation.py').read_text())
        sliding = [node for node in slides.body if isinstance(node, ast.FunctionDef)]
        exec(compile(ast.Module(body=sliding, type_ignores=[]), 'panel_animation.py', 'exec'), namespace)
        exec(compile(ast.Module(body=helpers, type_ignores=[]), 'shell_widgets.py', 'exec'), namespace)
        tree = ast.parse((root / 'control_center.py').read_text())
        control = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                       and node.name == 'StatusControls')
        namespace.update(Gdk=Gdk, GtkLayerShell=Mock(), backend=Mock(),
                         get_choice=lambda _: "disabled", threading=threading,
                         LockStateMonitor=lambda changed: (changed(False), Mock())[1],
                         launch_settings=Mock(return_value=False),
                         create_power_menu=Mock(side_effect=lambda *args: Gtk.Menu()),
                         _prepare_launcher_dialog=lambda *args, **kwargs: None)
        exec(compile(ast.Module(body=[control], type_ignores=[]), 'control_center.py', 'exec'), namespace)
        calendar_tree = ast.parse((root / 'calendar_pane.py').read_text())
        calendar = next(node for node in calendar_tree.body if isinstance(node, ast.ClassDef))
        namespace.update(datetime=datetime, ClockLabel=Gtk.Label,
                         system_clock_time=lambda now: now.strftime('%H:%M'))
        exec(compile(ast.Module(body=[calendar], type_ignores=[]),
                     'calendar_pane.py', 'exec'), namespace)
        cls.CalendarPane = namespace['CalendarPane']
        cls.Controls = namespace['StatusControls']
        cls.backend = namespace['backend']
        cls.launch_settings = namespace['launch_settings']
        layout = ast.parse((root / 'mobile_layout.py').read_text())
        inset = next(node for node in layout.body if isinstance(node, ast.FunctionDef)
                     and node.name == 'inset_content')
        shade = ast.parse((root / 'mobile_control_center.py').read_text())
        mobile_controls = next(node for node in shade.body if isinstance(node, ast.ClassDef))
        namespace['load_layout'] = lambda: dict.fromkeys(
            ('safe_inset_top', 'safe_inset_bottom', 'safe_inset_left', 'safe_inset_right'), 0)
        exec(compile(ast.Module(body=[inset, mobile_controls], type_ignores=[]),
                     'mobile_control_center.py', 'exec'), namespace)
        cls.MobileControls = namespace['MobileStatusControls']
        tree = ast.parse((root / 'desktop.py').read_text())
        launcher = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                        and node.name == 'ApplicationLauncher')
        apps = [SimpleNamespace(get_icon=lambda: None,
                                get_display_name=lambda i=i: f'Test App {i}')
                for i in range(24)]
        catalog = type('TestCatalog', (), {'_applications': lambda self: apps})
        namespace.update(Gio=Gio, ApplicationCatalog=catalog,
                         getpass=SimpleNamespace(getuser=lambda: 'Test user'),
                         attach_application_menu=lambda *args: None,
                         launch_application=Mock(return_value=False))
        exec(compile(ast.Module(body=[launcher], type_ignores=[]), 'desktop.py', 'exec'), namespace)
        cls.Launcher = namespace['ApplicationLauncher']
        cls.launch = namespace['launch_application']
        import html
        import urllib.parse
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import GdkPixbuf, Pango
        tree = ast.parse((root / 'notification.py').read_text())
        notifications = [node for node in tree.body if isinstance(node, ast.ClassDef)
                         and node.name in {'Notification', 'NotificationBanner', 'NotificationCenter'}]
        namespace.update(html=html, urllib=urllib, os=os, GdkPixbuf=GdkPixbuf, Pango=Pango,
                         GST_AVAILABLE=False, GTK_LAYER_SHELL_AVAILABLE=False, LOGGER=Mock())
        exec(compile(ast.Module(body=notifications, type_ignores=[]), 'notification.py', 'exec'), namespace)
        cls.Notification = namespace['Notification']
        cls.Banner = namespace['NotificationBanner']
        cls.Center = namespace['NotificationCenter']

    def setUp(self):
        self.parent = self.Gtk.Window()
        self.parent.set_default_size(600, 600)
        self.parent.show_all()
        self.refresh = patch.object(self.Controls, 'refresh', return_value=True)
        self.refresh.start()
        self.addCleanup(self.refresh.stop)
        self.controls = self.Controls(self.parent, 20, bottom_right=True)
        self.controls.data = {
            'audio': {'volume': 40, 'muted': False},
            'network': {'wifi': True, 'wireless': True, 'text': 'Connected to test network'},
            'bt': {'powered': True, 'adapters': ['test']},
            'pwr': {'text': 'Battery 80%'},
            'brightness': {'devices': [{'name': 'display', 'percent': 60}]},
        }
        self.addCleanup(self.parent.destroy)

    def settle(self, check):
        loop = self.GLib.MainLoop()
        timeout = [False]
        def expired():
            timeout[0] = True
            loop.quit()
            return False
        def poll():
            if check():
                loop.quit()
                return False
            return True
        deadline = self.GLib.timeout_add(2500, expired)
        poll_id = self.GLib.timeout_add(10, poll)
        loop.run()
        if timeout[0]:
            self.GLib.source_remove(poll_id)
        else:
            self.GLib.source_remove(deadline)
        self.assertFalse(timeout[0], 'GTK animation did not finish')

    def open_panel(self):
        self.controls.show()
        self.stack = self.controls.dialog.get_child()
        self.assertIsInstance(self.stack, self.Gtk.Stack)
        # GtkStack marks the transition running before the first layout frame.
        self.settle(lambda: self.stack.get_transition_running()
                    and self.stack.get_child_by_name('open').get_allocated_width() > 1)

    def test_calendar_clock_toggle_browsing_today_and_cleanup(self):
        pane = self.CalendarPane(self.parent)
        self.parent.add(pane.button)
        self.parent.show_all()
        pane.button.clicked()
        self.assertTrue(pane.dialog.get_visible())
        now = datetime.now()
        self.assertEqual(pane.time_label.get_text(), now.strftime('%H:%M'))
        self.assertEqual(pane.date_label.get_text(), now.strftime('%A, %B %-d, %Y'))
        self.assertEqual(pane.calendar.get_date(), (now.year, now.month - 1, now.day))
        self.assertTrue(pane.calendar.get_day_is_marked(now.day))
        pane.calendar.select_month((now.month + 5) % 12, now.year)
        browsed = pane.calendar.get_date()
        pane._update()
        self.assertEqual(pane.calendar.get_date(), browsed)
        self.assertFalse(pane.calendar.get_day_is_marked(now.day))
        pane._today()
        self.assertEqual(pane.calendar.get_date(), (now.year, now.month - 1, now.day))
        self.assertTrue(pane.calendar.get_day_is_marked(now.day))
        self.settle(lambda: not pane.dialog.get_child().get_transition_running())
        pane.button.clicked()
        self.settle(lambda: pane.dialog is None)
        self.assertIsNone(pane._timer)
        pane.button.clicked()
        self.settle(lambda: not pane.dialog.get_child().get_transition_running())
        from gi.repository import Gdk
        self.assertTrue(pane._key(None, SimpleNamespace(keyval=Gdk.KEY_Escape)))
        self.settle(lambda: pane.dialog is None)
        pane.button.clicked()
        pane.dialog.destroy()
        self.assertIsNone(pane._timer)
        self.assertIsNone(pane.dialog)

    def test_media_between_levels_and_tiles_tracks_playback(self):
        controls = self.controls
        controls.show()
        self.assertEqual(controls.body.get_children()[:3], [controls.levels, controls.media, controls.tiles])
        self.assertFalse(controls.media.get_visible())
        controls.data['media'] = dict(name='player', playing=True, title='Song ' * 80,
                                      artist='Artist', CanPause=True, CanGoNext=True)
        controls._sync()
        self.assertTrue(controls.media.get_visible())
        self.assertEqual(controls.media_artist.get_text(), 'Artist')
        self.assertFalse(controls.media_buttons['Previous'].get_sensitive())
        toggle = controls.media_buttons['PlayPause']
        self.assertEqual(toggle.get_tooltip_text(), 'Pause')
        with patch.object(self.backend, 'media_command') as command:
            controls.media_buttons['Next'].clicked()
            controls.pending.pop('media')()
            command.assert_called_once_with('player', 'Next')
        controls.data['media'].update(playing=False, CanPlay=True)
        controls._sync()
        self.assertEqual(toggle.get_tooltip_text(), 'Play')
        controls.data.pop('media')
        controls._sync()
        controls.dialog.show_all()
        self.assertFalse(controls.media.get_visible())

    def test_mpris_debug_is_gated_and_refreshes_without_an_active_player(self):
        controls = self.controls
        controls.show()
        gesture = Mock()
        controls._open_mpris_debug(gesture)
        self.assertIsNone(controls._mpris_debug_window)
        gesture.set_state.assert_not_called()

        globals_ = self.Controls._open_mpris_debug.__globals__
        layer_shell = globals_['GtkLayerShell']
        with patch.dict(globals_, get_choice=lambda _: 'enabled'), \
                patch.object(layer_shell, 'is_layer_window', return_value=True), \
                patch.object(layer_shell, 'init_for_window') as init_layer_window, \
                patch.object(self.backend, 'mpris_debug_text', side_effect=['First snapshot',
                                                                          'Second snapshot',
                                                                          'Second snapshot']):
            controls._sync()
            self.assertTrue(controls.media.get_visible())
            controls._open_mpris_debug(gesture)
            window = controls._mpris_debug_window
            self.assertIsNotNone(window)
            self.assertTrue(window.get_decorated())
            self.assertIsNone(controls.dialog)
            init_layer_window.assert_not_called()
            controls._open_mpris_debug(gesture)
            self.assertIs(controls._mpris_debug_window, window)
            scroller = window.get_child()
            buffer = scroller.get_child().get_buffer()

            def displayed():
                return buffer.get_text(*buffer.get_bounds(), True)

            self.settle(lambda: displayed() == 'First snapshot'
                        and scroller.get_allocated_width() >= 600
                        and scroller.get_allocated_height() >= 400)
            self.settle(lambda: displayed() == 'Second snapshot')
            controls._set_locked(True)
            self.assertIsNone(controls._mpris_debug_window)

    def test_real_controls_slide_at_constant_size_and_remain_usable(self):
        self.open_panel()
        sizes, offsets = [], []
        def finished():
            panel = self.stack.get_child_by_name('open')
            sizes.append((panel.get_allocated_width(), panel.get_allocated_height()))
            offsets.append(panel.get_parent_window().get_position()[0])
            return not self.stack.get_transition_running()
        self.settle(finished)
        self.assertEqual(len(set(sizes)), 1, sizes)
        self.assertTrue(any(x > 0 for x in offsets), offsets)
        self.assertEqual(offsets[-1], 0)
        self.assertTrue(self.controls.volume.get_mapped())
        self.assertTrue(self.controls.wifi.get_mapped())
        self.assertGreater(self.controls.volume.get_allocated_width(), 100)
        self.controls.volume.set_value(55)
        self.assertEqual(self.controls.volume.get_value(), 55)
        panel = self.stack.get_child_by_name('open')
        footer = panel.get_children()[-1]
        close = next(button for button in footer.get_children() if button.get_label() == 'Close')
        # The close button must occupy the bottom of the panel, not be clipped.
        self.assertGreater(footer.get_allocation().y, panel.get_allocated_height() / 2)
        self.assertGreater(close.get_allocated_height(), 1)
        output = os.environ.get('YUI_GTK_QA_DIR')
        if output:
            from gi.repository import Gdk
            path = Path(output)
            path.mkdir(parents=True, exist_ok=True)
            dialog = self.controls.dialog
            pixbuf = Gdk.pixbuf_get_from_window(dialog.get_window(), 0, 0,
                                              dialog.get_allocated_width(), dialog.get_allocated_height())
            pixbuf.savev(str(path / 'control-center.png'), 'png', [], [])
        close.clicked()
        self.assertIsNotNone(self.controls.dialog)
        self.assertEqual(self.stack.get_transition_type(), self.Gtk.StackTransitionType.SLIDE_RIGHT)
        self.settle(lambda: self.controls.dialog is None)

    def test_reopen_and_destroy_during_animation(self):
        self.open_panel()
        self.controls.dialog.hide()
        self.controls.show()
        self.settle(lambda: self.stack.get_transition_running())
        self.controls.dialog.destroy()
        self.assertIsNone(self.controls.dialog)
        self.open_panel()
        self.settle(lambda: not self.stack.get_transition_running())
        self.assertEqual(self.stack.get_visible_child_name(), 'open')

    def test_brightness_picker_keeps_one_slider_visible_and_follows_available_devices(self):
        self.controls.data['brightness']['devices'] = [
            {'name': 'internal', 'percent': 30}, {'name': 'external', 'percent': 60}]
        self.open_panel()
        self.settle(lambda: not self.stack.get_transition_running())
        picker = self.controls.brightness_picker
        self.assertTrue(picker.get_visible())
        self.assertEqual(picker.get_active_id(), 'internal')
        self.assertTrue(self.controls.brightness['internal'].get_mapped())
        self.assertFalse(self.controls.brightness['external'].get_mapped())
        picker.set_active_id('external')
        slider = self.controls.brightness['external']
        self.assertTrue(slider.get_mapped())
        self.assertEqual(slider.get_value(), 60)
        with patch.object(self.controls, 'change') as change:
            slider.set_value(65)
            self.assertEqual(change.call_args.args[0], 'brightness:external')
        self.controls.data['brightness']['devices'].reverse()
        self.controls._sync()
        self.assertEqual(picker.get_active_id(), 'external')
        self.controls.data['brightness']['devices'].pop(0)
        self.controls._sync()
        self.assertFalse(picker.get_visible())
        self.assertEqual(picker.get_active_id(), 'internal')
        self.controls.data['brightness']['devices'].clear()
        self.controls._sync()
        self.assertEqual(self.controls.brightness_stack.get_visible_child_name(), 'unavailable')
        from gi.repository import Gdk
        self.assertTrue(self.controls._key(None, SimpleNamespace(keyval=Gdk.KEY_Escape)))
        self.settle(lambda: self.controls.dialog is None)

    def test_mobile_shade_builds_with_and_without_backlights(self):
        shade = self.MobileControls(self.parent, 20)
        for devices in ([], [{'name': 'panel', 'percent': 30}, {'name': 'keyboard', 'percent': 60}]):
            with self.subTest(devices=devices):
                shade.data = {'brightness': {'devices': devices}}
                shade.show()
                self.settle(lambda: shade._animation is None)
                self.assertTrue(shade.volume.get_mapped())
                self.assertEqual(shade.brightness_picker.get_mapped(), bool(devices))
                if devices:
                    self.assertEqual(shade.brightness_picker.get_active_id(), 'panel')
                else:
                    self.assertEqual(shade.brightness_stack.get_visible_child_name(), 'unavailable')
                shade.dialog.destroy()

    def test_tile_shortcuts_open_sections_without_toggling_and_click_still_toggles(self):
        self.open_panel()
        self.settle(lambda: not self.stack.get_transition_running())
        self.launch_settings.reset_mock()
        with patch.object(self.controls, 'change') as change:
            for index, section in enumerate(('wifi', 'bluetooth', 'audio', 'power')):
                for gesture_offset, args in ((0, (0.0, 0.0)), (1, (1, 0.0, 0.0))):
                    self.launch_settings.reset_mock()
                    gesture = self.controls.tile_gestures[index * 2 + gesture_offset]
                    gesture.emit('pressed', *args)
                    self.settle(lambda: self.launch_settings.called)
                    self.launch_settings.assert_called_once()
                    self.assertEqual(self.launch_settings.call_args.args[0], section)
            change.assert_not_called()
            self.controls.wifi.clicked()
            self.assertFalse(self.controls.wifi.get_active())
            self.assertEqual(change.call_args.args[0], 'wifi')

    def test_launcher_slides_up_and_reopens_after_escape(self):
        launcher = self.Launcher()
        self.addCleanup(launcher.destroy)
        launcher.show_all()
        launcher.present()
        stack = launcher.get_child()
        self.assertIsInstance(stack, self.Gtk.Stack)
        self.assertEqual(stack.get_transition_type(), self.Gtk.StackTransitionType.NONE)
        panel = stack.get_child_by_name('open')
        self.settle(lambda: stack.get_transition_running()
                    and panel.get_allocated_width() > 1)
        self.assertEqual(stack.get_transition_type(), self.Gtk.StackTransitionType.SLIDE_UP)
        sizes, offsets = [], []
        def finished():
            sizes.append((panel.get_allocated_width(), panel.get_allocated_height()))
            offsets.append(panel.get_parent_window().get_position()[1])
            return not stack.get_transition_running()
        self.settle(finished)
        self.assertEqual(len(set(sizes)), 1, sizes)
        self.assertTrue(any(y > 0 for y in offsets), offsets)
        self.assertEqual(offsets[-1], 0)
        scroller = panel.get_children()[-1]
        app_list = scroller.get_child().get_child()
        button = app_list.get_children()[0].get_child()
        self.assertTrue(button.get_mapped())
        self.launch.reset_mock()
        button.clicked()
        self.launch.assert_called_once()
        from gi.repository import Gdk
        launcher._on_key_press(launcher, SimpleNamespace(keyval=Gdk.KEY_Escape))
        self.assertTrue(launcher.get_visible())
        self.assertEqual(stack.get_transition_type(), self.Gtk.StackTransitionType.SLIDE_DOWN)
        self.settle(lambda: not launcher.get_visible())
        launcher.toggle()
        self.settle(lambda: stack.get_transition_running())
        self.settle(lambda: not stack.get_transition_running())
        self.assertEqual(stack.get_visible_child_name(), 'open')

    def test_reopening_control_center_cancels_pending_close(self):
        self.open_panel()
        self.settle(lambda: not self.stack.get_transition_running())
        dialog = self.controls.dialog
        self.controls._dismiss_dialog()
        self.assertTrue(self.stack.get_transition_running())
        self.controls.show()
        self.settle(lambda: not self.stack.get_transition_running())
        self.assertIs(self.controls.dialog, dialog)
        self.assertTrue(dialog.get_visible())
        self.assertEqual(self.stack.get_visible_child_name(), 'open')

    def test_close_with_animations_disabled_does_not_wait(self):
        self.open_panel()
        self.settle(lambda: not self.stack.get_transition_running())
        settings = self.Gtk.Settings.get_default()
        settings.set_property('gtk-enable-animations', False)
        try:
            self.controls._dismiss_dialog()
            self.assertIsNone(self.controls.dialog)
        finally:
            settings.set_property('gtk-enable-animations', True)

    def test_notification_slides_from_right_without_mapping_empty_banner(self):
        banner = self.Banner()
        self.addCleanup(banner.destroy)
        self.assertFalse(banner.get_mapped())
        notice = self.Notification('Test app', '', 'Test notification',
                                   'A long message that wraps across multiple lines. ' * 8,
                                   0, [('test', 'Test action')], {})
        banner.set_notification(notice)
        invoked, dismissed = Mock(), Mock()
        banner.set_handlers(Mock(), invoked, dismissed)
        width, height = banner.get_layout_size()
        from gi.repository import Gdk
        banner.place(20, 20, width, height, Gdk.Rectangle(x=0, y=0, width=1200, height=900))
        banner.show()
        stack = banner.get_child()
        self.settle(lambda: stack.get_transition_running()
                    and stack.get_child_by_name('open').get_allocated_width() > 1)
        self.assertEqual(stack.get_transition_type(), self.Gtk.StackTransitionType.SLIDE_LEFT)
        self.settle(lambda: not stack.get_transition_running())
        self.assertGreater(banner.message.get_allocated_height(), 20)
        self.assertTrue(banner.title.get_mapped())
        self.assertFalse(banner.icon.get_visible())
        banner.actions_box.get_children()[0].clicked()
        invoked.assert_called_once_with('test')
        banner.close_button.clicked()
        dismissed.assert_called_once_with()

    def test_visible_notification_updates_without_restarting_slide(self):
        center = self.Center()
        notice = self.Notification('Test app', '', 'First', 'Body', 0, [], {})
        center.show_notification(1, notice)
        banner = center.notifications_by_id[1]['banner']
        self.addCleanup(banner.destroy)
        stack = banner.get_child()
        self.settle(lambda: stack.get_transition_running())
        self.settle(lambda: not stack.get_transition_running())
        notice.summary = 'Updated'
        center.show_notification(1, notice)
        self.assertIs(center.notifications_by_id[1]['banner'], banner)
        self.assertFalse(stack.get_transition_running())
        self.assertEqual(banner.title.get_text(), 'Updated')
        center.show_notification(2, notice)
        second = center.notifications_by_id[2]['banner']
        self.addCleanup(second.destroy)
        self.assertNotEqual(center._target_y(0), center._target_y(1))
        self.assertTrue(center.hide_notification(1))
        self.assertTrue(center.hide_notification(2))

    def test_notification_size_stays_bounded_for_long_content(self):
        center = self.Center()
        self.addCleanup(center.hide_notification, 1)
        notice = self.Notification('App ' * 200, '', '', '', 0,
                                   [('open', 'Open'), ('long', 'Action ' * 200)] * 8, {})
        for summary in ('a' * 2000, 'Long title ' * 200, 'Long title\n' * 200):
            with self.subTest(summary=summary[:20]):
                notice.summary = summary
                notice.body = '<b>First line</b>\n' + 'Message details\n' * 200
                center.show_notification(1, notice)
                banner = center.notifications_by_id[1]['banner']
                self.settle(lambda: banner.message.get_mapped()
                            and banner.get_size() == banner.get_layout_size())
                self.assertEqual(banner.get_allocated_width(), self.Banner.WIDTH)
                self.assertLessEqual(banner.title.get_layout().get_line_count(), 2)
                self.assertTrue(banner.title.get_layout().is_ellipsized())
                self.assertLessEqual(banner.message_scroll.get_allocated_height(),
                                     self.Banner.MAX_BODY_HEIGHT)
                body_scroll = banner.message_scroll.get_vadjustment()
                self.assertGreater(body_scroll.get_upper(), body_scroll.get_page_size())
                action_scroll = banner.actions_scroll.get_hadjustment()
                self.assertGreater(action_scroll.get_upper(), action_scroll.get_page_size())

        tall_height = banner.get_allocated_height()
        center.show_notification(1, self.Notification('Test app', '', 'Short title',
                                                       'Short body', 0, [], {}))
        self.settle(lambda: banner.get_size() == banner.get_layout_size())
        self.assertLess(banner.get_allocated_height(), tall_height)


if __name__ == '__main__':
    unittest.main()
