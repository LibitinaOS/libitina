#!/usr/bin/env python3
# Forum - cross formfactor browser for LibitinaOS (has nothing to do with worst hr player)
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

# the following code was grabbed from a prototype on my Raspberry Pi 5
# this is most likely a bad way to do stuff but anyway!!! :3
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import quote_plus
import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Handy', '1')
gi.require_version('WebKit2', '4.1')
from gi.repository import Gtk, Gdk, Gio, GLib, Handy, WebKit2

from webapp import READ_MANIFEST, install_web_app, is_web_url

APP_ID = 'org.libitina.Forum'
APP_NAME = 'Forum'
HOME_PAGE = 'https://dansalva.to/'
SEARCH_URL = 'https://duckduckgo.com/?q='
CSS = """
.tv-toolbar { padding: 0 2px; min-height: 0; }
.tv-toolbar button, .tv-toolbar entry { min-height: 22px; margin: 0; }
.tv-toolbar button { min-width: 22px; padding: 2px; }
.tv-keyboard { padding: 4px; }
.tv-keyboard button { min-height: 26px; min-width: 24px; padding: 3px; }
.mobile-toolbar button { min-height: 32px; min-width: 32px; }
"""
SPATIAL_NAVIGATION = r'''
(function(direction) {
 const elements = [...document.querySelectorAll('a[href],button,input:not([type="hidden"]),textarea,select,[tabindex]:not([tabindex="-1"]),[role="button"],[contenteditable="true"]')].filter(el => {
  const r = el.getBoundingClientRect(), s = getComputedStyle(el);
  return !el.disabled && r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
 });
 const visible = elements.filter(el => { const r = el.getBoundingClientRect(); return r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth; });
 const active = document.activeElement;
 function focus(el) { el.focus({preventScroll:true}); el.scrollIntoView({block:'nearest',inline:'nearest',behavior:'smooth'}); }
 if (!elements.includes(active) && visible.length) { focus(visible[0]); return; }
 const r = active.getBoundingClientRect();
 const cx = r.left+r.width/2, cy = r.top+r.height/2;
 let best = null, score = Infinity;
 for (const el of visible) {
  if (el === active) continue;
  const b = el.getBoundingClientRect(), dx = b.left+b.width/2-cx, dy = b.top+b.height/2-cy;
  const p = {left:-dx,right:dx,up:-dy,down:dy}[direction];
  const s = Math.abs(['left','right'].includes(direction)?dy:dx);
  if (p > 1 && p+s*3 < score) { best=el; score=p+s*3; }
 }
 if (best) focus(best);
 else window.scrollBy({top:direction==='down'?250:direction==='up'?-250:0,left:direction==='right'?250:direction==='left'?-250:0,behavior:'smooth'});
})
'''

class BrowserWindow(Handy.ApplicationWindow):
    def __init__(self, application, tv=False, initial_url=None):
        super().__init__(application=application)
        self.tv = tv
        self.spatial_navigation = tv
        self.physical_keyboard = False
        self.mobile = None
        self.loading = False
        self.keyboard_visible = False
        self.keyboard_shift = False
        self.keyboard_symbols = False
        self.keyboard_target = 'address'
        self.set_title(application.web_app_name or APP_NAME)
        self.set_wmclass(application.window_id, application.window_id)
        self.set_default_size(1100, 720)
        self.set_size_request(280, 240)
        self.install_css()
        self.create_webview()
        if application.web_app_name:
            self.build_web_app_interface()
            self.show_all()
            if self.tv:
                self.fullscreen()
            self.webview.load_uri(initial_url)
            self.webview.grab_focus()
            return
        self.build_interface()
        self.connect('key-press-event', self.on_key_press)
        if self.tv:
            self.watch_pointer(self.root)

        self.connect('size-allocate', self.on_resize)
        self.show_all()
        self.mobile_toolbar.hide()
        self.mobile = None
        self.progress.hide()
        if self.tv:
            self.keyboard_revealer.set_reveal_child(False)
            self.get_style_context().add_class('tv-mode')
            self.fullscreen()
        else:
            self.mobile = None
            self.on_resize(self, self.get_allocation())
        self.navigate(initial_url or HOME_PAGE)
        if self.tv:
            self.address.grab_focus()
        else:
            self.webview.grab_focus()
        self.update_navigation()

    def install_css(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def create_webview(self):
        application = self.get_application()
        if application.web_app_name:
            profile = hashlib.sha256(application.window_id.encode('utf-8')).hexdigest()
            data = Path(GLib.get_user_data_dir()) / 'pixel-browser' / 'profiles' / profile
            cache = Path(GLib.get_user_cache_dir()) / 'pixel-browser' / 'profiles' / profile
        else:
            data = Path(GLib.get_user_data_dir()) / 'pixel-browser'
            cache = Path(GLib.get_user_cache_dir()) / 'pixel-browser'
        for path in (data, cache):
            path.mkdir(parents=True, exist_ok=True)
        self.manager = WebKit2.WebsiteDataManager(base_data_directory=str(data), base_cache_directory=str(cache))
        self.context = WebKit2.WebContext.new_with_website_data_manager(self.manager)
        self.context.get_cookie_manager().set_persistent_storage(str(data / 'cookies.sqlite'), WebKit2.CookiePersistentStorage.SQLITE)
        self.content_manager = WebKit2.UserContentManager()
        if self.tv:
            self.content_manager.add_style_sheet(WebKit2.UserStyleSheet.new(':focus-visible { outline: auto !important; outline-offset: 2px !important; }', WebKit2.UserContentInjectedFrames.ALL_FRAMES, WebKit2.UserStyleLevel.USER, None, None))
        self.webview = WebKit2.WebView(web_context=self.context, user_content_manager=self.content_manager)
        self.webview.get_settings().set_property('enable-developer-extras', not self.tv)
        if self.tv:
            self.webview.set_zoom_level(1.0)
        self.webview.connect('decide-policy', self.on_decide_policy)
        self.webview.connect('create', self.on_create_webview)
        if self.get_application().web_app_name:
            return
        for signal, callback in [('notify::uri', self.on_uri_changed), ('notify::title', self.on_title_changed), ('notify::estimated-load-progress', self.on_progress_changed), ('load-changed', self.on_load_changed), ('load-failed', self.on_load_failed)]:
            self.webview.connect(signal, callback)

    def make_button(self, icon, tooltip, callback):
        button = Gtk.Button()
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        button.set_tooltip_text(tooltip)
        button.set_can_focus(True)
        button.connect('clicked', callback)
        return button

    def navigation_buttons(self):
        return [self.make_button('go-previous-symbolic', 'Back', lambda *_: self.webview.go_back()), self.make_button('go-next-symbolic', 'Forward', lambda *_: self.webview.go_forward()), self.make_button('view-refresh-symbolic', 'Reload', self.reload_or_stop), self.make_button('go-home-symbolic', 'Home', lambda *_: self.navigate(HOME_PAGE))]

    def build_web_app_interface(self):
        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(self.root)
        if not self.tv:
            self.header = Handy.HeaderBar()
            self.header.set_title(self.get_title())
            self.header.set_show_close_button(True)
            self.root.pack_start(self.header, False, False, 0)
        self.root.pack_start(self.webview, True, True, 0)

    def build_interface(self):
        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(self.root)
        self.header = Handy.HeaderBar()
        self.header.set_show_close_button(not self.tv)
        self.header.set_title(APP_NAME)
        if self.tv:
            self.header.get_style_context().add_class('tv-toolbar')
        self.root.pack_start(self.header, False, False, 0)
        self.back_button, self.forward_button, self.reload_button, self.home_button = self.navigation_buttons()
        for button in (self.back_button, self.forward_button, self.reload_button, self.home_button):
            self.header.pack_start(button)
        self.address = Gtk.Entry()
        self.address.set_hexpand(True)
        self.address.set_placeholder_text('Search or enter an address')
        self.address.set_input_purpose(Gtk.InputPurpose.URL)
        self.address.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, 'go-jump-symbolic')
        self.address.connect('activate', self.on_address_activate)
        self.address.connect('icon-press', lambda *_: self.on_address_activate(self.address))
        self.address_clamp = Handy.Clamp()
        self.address_clamp.set_maximum_size(900)
        self.address_clamp.set_tightening_threshold(400)
        self.address_clamp.set_hexpand(True)
        self.address_clamp.add(self.address)
        self.header.set_custom_title(self.address_clamp)
        self.menu_button = Gtk.MenuButton()
        self.menu_button.set_image(Gtk.Image.new_from_icon_name('open-menu-symbolic', Gtk.IconSize.BUTTON))
        self.build_menu()
        self.header.pack_end(self.menu_button)
        if self.tv:
            self.keyboard_button = self.make_button('input-keyboard-symbolic', 'On-screen keyboard', lambda *_: self.open_keyboard('address', force=True))
            self.page_button = self.make_button('go-down-symbolic', 'Focus webpage', lambda *_: self.focus_page())
            self.header.pack_end(self.keyboard_button)
            self.header.pack_end(self.page_button)
        self.progress = Gtk.ProgressBar()
        self.progress.set_no_show_all(True)
        self.root.pack_start(self.progress, False, False, 0)
        self.root.pack_start(self.webview, True, True, 0)
        self.mobile_toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, homogeneous=True)
        self.mobile_toolbar.get_style_context().add_class('mobile-toolbar')
        self.mobile_back, self.mobile_forward, self.mobile_reload, self.mobile_home = self.navigation_buttons()
        for button in (self.mobile_back, self.mobile_forward, self.mobile_reload, self.mobile_home):
            self.mobile_toolbar.pack_start(button, True, True, 0)
        self.root.pack_start(self.mobile_toolbar, False, False, 0)
        if self.tv:
            self.build_keyboard()

    def build_menu(self):
        menu = Gtk.Menu()
        for label, callback in [('Home', lambda *_: self.navigate(HOME_PAGE)), ('Reload', lambda *_: self.webview.reload()), ('Zoom in', lambda *_: self.change_zoom(.1)), ('Zoom out', lambda *_: self.change_zoom(-.1)), ('Reset zoom', lambda *_: self.reset_zoom()), ('Fullscreen', lambda *_: self.toggle_fullscreen()), ('Install as app', self.on_install_web_app), ('Quit', lambda *_: self.get_application().quit())]:
            item = Gtk.MenuItem(label=label)
            item.connect('activate', callback)
            menu.append(item)
            if callback == self.on_install_web_app:
                self.install_item = item
        menu.show_all()
        self.menu_button.set_popup(menu)

    def on_install_web_app(self, *_):
        uri = self.webview.get_uri()
        self.install_item.set_sensitive(False)

        def finished(webview, result, *_):
            self.update_navigation()
            try:
                metadata = json.loads(webview.call_async_javascript_function_finish(result).to_string())
                if uri != webview.get_uri():
                    return
                name = install_web_app(metadata, Path(__file__).resolve().with_name('launch.sh'))
                self.show_install_message(Gtk.MessageType.INFO, f'Installed {name}')
            except (GLib.Error, OSError, ValueError) as error:
                self.show_install_message(Gtk.MessageType.ERROR, 'Could not install this web app', str(error))

        self.webview.call_async_javascript_function(
            READ_MANIFEST, -1, None, APP_ID, None, None, finished, None)

    def show_install_message(self, message_type, message, detail=None):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, destroy_with_parent=True,
                                   message_type=message_type, buttons=Gtk.ButtonsType.OK, text=message)
        if detail:
            dialog.format_secondary_text(detail)
        dialog.connect('response', lambda widget, *_: widget.destroy())
        dialog.show()

    def on_resize(self, widget, allocation):
        if self.tv or not hasattr(self, 'mobile_toolbar'):
            return
        mobile = allocation.width < 650
        if mobile == self.mobile:
            return
        self.mobile = mobile
        for button in (self.back_button, self.forward_button, self.reload_button, self.home_button):
            button.set_visible(not mobile)
        self.mobile_toolbar.set_visible(mobile)

    def normalize_url(self, text):
        text = text.strip()
        if not text:
            return HOME_PAGE
        if re.match(r'^https?://', text, re.I) or text == 'about:blank':
            return text
        if re.match(r'^(localhost|(\d{1,3}\.){3}\d{1,3})(:\d+)?(/.*)?$', text):
            return 'http://' + text
        if '.' in text and not any(c.isspace() for c in text):
            return 'https://' + text
        return SEARCH_URL + quote_plus(text)

    def navigate(self, text):
        uri = self.normalize_url(text)
        self.address.set_text(uri)
        self.webview.load_uri(uri)
        self.webview.grab_focus()

    def on_address_activate(self, entry):
        if self.tv:
            self.close_keyboard()
        self.navigate(entry.get_text())

    def on_uri_changed(self, webview, param):
        uri = webview.get_uri()
        if uri and not self.address.has_focus():
            self.address.set_text(uri)
        self.update_navigation()

    def on_title_changed(self, webview, param):
        self.set_title(f'{webview.get_title() or APP_NAME} — {APP_NAME}')

    def on_progress_changed(self, webview, param):
        self.progress.set_fraction(webview.get_estimated_load_progress())

    def set_loading(self, loading):
        self.loading = loading
        self.progress.set_visible(loading)
        icon = 'process-stop-symbolic' if loading else 'view-refresh-symbolic'
        for button in (self.reload_button, self.mobile_reload):
            button.get_image().set_from_icon_name(icon, Gtk.IconSize.BUTTON)

    def on_load_changed(self, webview, event):
        if event == WebKit2.LoadEvent.STARTED:
            self.set_loading(True)
        elif event == WebKit2.LoadEvent.FINISHED:
            self.set_loading(False)
        self.update_navigation()

    def on_load_failed(self, webview, event, uri, error):
        self.set_loading(False)
        return False

    def update_navigation(self):
        self.install_item.set_sensitive(not self.loading and is_web_url(self.webview.get_uri()))
        for button in (self.back_button, self.mobile_back):
            button.set_sensitive(self.webview.can_go_back())
        for button in (self.forward_button, self.mobile_forward):
            button.set_sensitive(self.webview.can_go_forward())

    def reload_or_stop(self, *_):
        if self.loading:
            self.webview.stop_loading()
        else:
            self.webview.reload()

    def on_decide_policy(self, webview, decision, kind):
        if kind == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            decision.ignore()
            if uri and uri.startswith(('http://', 'https://')):
                self.webview.load_uri(uri)
            return True
        return False

    def on_create_webview(self, webview, action):
        uri = action.get_request().get_uri()
        if uri and uri.startswith(('http://', 'https://')):
            GLib.idle_add(self.load_popup, uri)
        return None

    def load_popup(self, uri):
        self.webview.load_uri(uri)
        return GLib.SOURCE_REMOVE

    def change_zoom(self, amount):
        self.webview.set_zoom_level(max(.5, min(3., self.webview.get_zoom_level()+amount)))

    def reset_zoom(self):
        self.webview.set_zoom_level(1.0)

    def toggle_fullscreen(self):
        window = self.get_window()
        if window and window.get_state() & Gdk.WindowState.FULLSCREEN:
            self.unfullscreen()
        else:
            self.fullscreen()

    def build_keyboard(self):
        self.keyboard_revealer = Gtk.Revealer()
        self.keyboard_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.keyboard_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.keyboard_box.get_style_context().add_class('tv-keyboard')
        self.keyboard_revealer.add(self.keyboard_box)
        self.root.pack_start(self.keyboard_revealer, False, False, 0)
        self.refresh_keyboard()

    def refresh_keyboard(self):
        for child in self.keyboard_box.get_children():
            self.keyboard_box.remove(child)
        rows = ['1234567890', '!@#$%^&*()', '-_=+[]{}', '/\\:;,.?'] if self.keyboard_symbols else ['1234567890', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm']
        self.keyboard_keys = []
        def add_row(keys):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3, homogeneous=True)
            for label, value in keys:
                button = Gtk.Button(label=label)
                button.connect('clicked', self.on_keyboard_key, value)
                if self.tv:
                    self.watch_pointer(button)
                row.pack_start(button, True, True, 0)
                self.keyboard_keys.append(button)
            self.keyboard_box.pack_start(row, False, False, 0)
        for chars in rows:
            chars = chars.upper() if self.keyboard_shift else chars
            add_row([(c, c) for c in chars])
        add_row([('Shift','SHIFT'), ('123 / ABC','SYMBOLS'), ('.','.'), ('/','/'), ('Space',' '), ('⌫','BACKSPACE'), ('Go / Enter','ENTER'), ('Close','CLOSE')])
        self.keyboard_box.show_all()

    def open_keyboard(self, target='address', force=False):
        if not self.tv or (not force and (self.physical_keyboard or not self.spatial_navigation)):
            return
        self.spatial_navigation = True
        self.physical_keyboard = False
        self.keyboard_target = target
        self.keyboard_visible = True
        self.keyboard_revealer.set_reveal_child(True)
        GLib.timeout_add(300, self.focus_keyboard)

    def focus_keyboard(self):
        if self.keyboard_visible and self.keyboard_keys:
            self.keyboard_keys[0].grab_focus()
        return GLib.SOURCE_REMOVE

    def close_keyboard(self):
        if not self.tv:
            return
        if not self.keyboard_visible:
            return
        self.keyboard_visible = False
        self.keyboard_revealer.set_reveal_child(False)
        (self.webview if self.keyboard_target == 'page' else self.address).grab_focus()

    def on_keyboard_key(self, button, key):
        if key in ('SHIFT', 'SYMBOLS'):
            if key == 'SHIFT':
                self.keyboard_shift = not self.keyboard_shift
            else:
                self.keyboard_symbols = not self.keyboard_symbols
            self.refresh_keyboard()
            self.focus_keyboard()
            return
        if key == 'CLOSE':
            self.close_keyboard()
            return
        if self.keyboard_target == 'page':
            self.type_into_page(key)
            return
        if key == 'ENTER':
            self.on_address_activate(self.address)
            return
        text = self.address.get_text()
        selection = self.address.get_selection_bounds()
        start, end = selection if selection else (self.address.get_position(),)*2
        if key == 'BACKSPACE':
            if start == end:
                start = max(0, start-1)
            text = text[:start]+text[end:]
            position = start
        else:
            text = text[:start]+key+text[end:]
            position = start+len(key)
        self.address.set_text(text)
        self.address.set_position(position)

    def type_into_page(self, key):
        if key == 'ENTER':
            self.run_js('(()=>{const el=document.activeElement;if(el && el.form) el.form.requestSubmit();else if(el) el.click();})();')
            self.close_keyboard()
        elif key == 'BACKSPACE':
            self.run_js("document.execCommand('delete', false, null);")
        else:
            self.run_js("document.execCommand('insertText', false, "+json.dumps(key)+');')

    def run_js(self, script, callback=None):
        self.webview.evaluate_javascript(script, -1, None, None, None, callback, None)

    def focus_page(self):
        self.webview.grab_focus()
        if self.spatial_navigation:
            self.run_js(SPATIAL_NAVIGATION + "('down');")

    def focus_toolbar(self):
        if self.keyboard_visible:
            self.close_keyboard()
        self.address.grab_focus()
        self.address.select_region(0, -1)

    def is_descendant(self, widget, parent):
        while widget is not None:
            if widget == parent:
                return True
            widget = widget.get_parent()
        return False

    def collect_focusable(self, parent):
        result = []
        if parent.get_can_focus() and parent.get_mapped() and parent.is_sensitive() and isinstance(parent, (Gtk.Button, Gtk.Entry)):
            result.append(parent)
        if isinstance(parent, Gtk.Container):
            for child in parent.get_children():
                result.extend(self.collect_focusable(child))
        return result

    def widget_center(self, widget):
        a = widget.get_allocation()
        return widget.translate_coordinates(self.root, a.width//2, a.height//2)

    def move_interface_focus(self, direction):
        current = self.get_focus()
        candidates = self.collect_focusable(self.keyboard_box if self.keyboard_visible else self.header)
        if not candidates:
            return
        if current not in candidates:
            candidates[0].grab_focus()
            return
        center = self.widget_center(current)
        if center is None:
            return
        cx, cy = center
        best, score = None, float('inf')
        for widget in candidates:
            if widget == current:
                continue
            coords = self.widget_center(widget)
            if coords is None:
                continue
            x,y = coords
            dx,dy = x-cx,y-cy
            p = {'left':-dx,'right':dx,'up':-dy,'down':dy}[direction]
            s = abs(dy if direction in ('left','right') else dx)
            if p > 2 and p+s*3 < score:
                best, score = widget, p+s*3
        if best:
            best.grab_focus()
        elif direction == 'down' and not self.keyboard_visible:
            self.focus_page()

    def activate_page_element(self):
        script = '''(()=>{const el=document.activeElement;if(!el || el===document.body)return 'none';if(el.isContentEditable || el.tagName==='TEXTAREA' || (el.tagName==='INPUT' && !['button','submit','checkbox','radio','reset','file','range','color'].includes(el.type)))return 'text';el.click();return 'clicked';})();'''
        def finished(webview, result, *_):
            try:
                if (self.spatial_navigation and not self.physical_keyboard and
                        webview.evaluate_javascript_finish(result).to_string() == 'text'):
                    self.open_keyboard('page')
            except GLib.Error:
                pass
        self.run_js(script, finished)

    def watch_pointer(self, widget):
        # Observe pointer events without consuming them.
        if not getattr(widget, '_pointer_watched', False):
            widget._pointer_watched = True
            widget.add_events(Gdk.EventMask.POINTER_MOTION_MASK |
                              Gdk.EventMask.BUTTON_PRESS_MASK |
                              Gdk.EventMask.SCROLL_MASK |
                              Gdk.EventMask.SMOOTH_SCROLL_MASK)
            widget.connect('event', self.on_input_event)
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                self.watch_pointer(child)

    def on_input_event(self, widget, event):
        if event.type in (Gdk.EventType.MOTION_NOTIFY,
                          Gdk.EventType.BUTTON_PRESS,
                          Gdk.EventType.SCROLL):
            self.spatial_navigation = False
        return False

    def on_key_press(self, widget, event):
        key = Gdk.keyval_name(event.keyval) or ''
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(event.state & Gdk.ModifierType.MOD1_MASK)
        if ctrl:
            actions = {'l':self.focus_toolbar,'r':self.webview.reload,'q':self.get_application().quit,'plus':lambda:self.change_zoom(.1),'equal':lambda:self.change_zoom(.1),'kp_add':lambda:self.change_zoom(.1),'minus':lambda:self.change_zoom(-.1),'kp_subtract':lambda:self.change_zoom(-.1),'0':self.reset_zoom}
            if key.lower() in actions:
                actions[key.lower()]()
                return True
        if alt and key in ('Left','Right'):
            (self.webview.go_back if key=='Left' else self.webview.go_forward)()
            return True
        if key == 'F5':
            self.webview.reload()
            return True
        if key == 'F11':
            self.toggle_fullscreen()
            return True
        if not self.tv:
            return False
        codepoint = Gdk.keyval_to_unicode(event.keyval)
        if codepoint and chr(codepoint).isalpha() and not (ctrl or alt):
            self.physical_keyboard = True
            self.spatial_navigation = False
            if self.keyboard_visible:
                target = self.keyboard_target
                self.close_keyboard()
                # Preserve the first physical character after switching focus.
                if target == 'page':
                    self.type_into_page(chr(codepoint))
                else:
                    self.on_keyboard_key(None, chr(codepoint))
                return True
            return False
        focus = self.get_focus()
        page_focused = self.is_descendant(focus, self.webview)
        if key in ('Menu','F1'):
            self.spatial_navigation = True
            self.physical_keyboard = False
            self.focus_toolbar()
        elif key == 'F2':
            if self.keyboard_visible:
                self.close_keyboard()
            else:
                self.open_keyboard('page' if page_focused else 'address', force=True)
        elif key in ('Escape','Back','XF86Back','GoBack','BrowserBack'):
            if key == 'Escape' and not self.spatial_navigation and not self.keyboard_visible:
                return False
            if self.keyboard_visible:
                self.close_keyboard()
            elif page_focused and self.webview.can_go_back():
                self.webview.go_back()
            else:
                self.focus_toolbar()
        elif key in ('XF86Forward','Forward'):
            self.webview.go_forward()
        elif key in ('XF86HomePage','HomePage'):
            self.navigate(HOME_PAGE)
        elif key in ('Left','Right','Up','Down'):
            if not self.spatial_navigation and not self.keyboard_visible:
                return False
            if page_focused and not self.keyboard_visible:
                self.run_js(SPATIAL_NAVIGATION+'('+json.dumps(key.lower())+');')
            else:
                self.move_interface_focus(key.lower())
        elif key in ('Return','KP_Enter','Select','OK'):
            if not self.spatial_navigation and not self.keyboard_visible:
                return False
            if page_focused and not self.keyboard_visible:
                self.activate_page_element()
            elif focus == self.address:
                self.open_keyboard('address')
            elif isinstance(focus, Gtk.MenuButton):
                focus.set_active(True)
            elif isinstance(focus, Gtk.Button):
                focus.clicked()
            else:
                return False
        else:
            return False
        return True

class BrowserApplication(Gtk.Application):
    def __init__(self, tv=False, initial_url=None, web_app_name=None, window_id=APP_ID):
        super().__init__(application_id=window_id if Gio.Application.id_is_valid(window_id) else None,
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.web_app_name = web_app_name
        self.window_id = window_id
        self.tv = tv
        self.initial_url = initial_url

    def do_startup(self):
        # GDK uses the program name as its Wayland toplevel app ID.
        GLib.set_prgname(self.window_id)
        Gdk.set_program_class(self.window_id)
        Gtk.Application.do_startup(self)
        Handy.init()

    def do_activate(self):
        window = self.get_active_window()
        if window is None:
            window = BrowserWindow(self, tv=self.tv, initial_url=self.initial_url)
        window.present()

def main():
    parser = argparse.ArgumentParser(description='Adaptive GTK 3 web browser')
    parser.add_argument('--tv', action='store_true', help='Enable fullscreen television interface')
    parser.add_argument('url', nargs='?', help='Initial URL or search query')
    parser.add_argument('--application-name', help='Standalone web app window title')
    parser.add_argument('--application-url', help='Standalone web app start URL')
    parser.add_argument('--application-id', help='Standalone web app window manager ID')
    args = parser.parse_args()
    app_options = (args.application_name, args.application_url, args.application_id)
    if any(option is not None for option in app_options):
        if not all(option and option.strip() for option in app_options):
            parser.error('--application-name, --application-url and --application-id are required together')
        if args.url is not None or not is_web_url(args.application_url):
            parser.error('standalone web apps require an HTTP(S) --application-url and no positional URL')
    tv = args.tv or os.environ.get('YUI_INTERFACE') == 'tv'
    return BrowserApplication(tv=tv, initial_url=args.application_url or args.url,
                              web_app_name=args.application_name,
                              window_id=args.application_id or APP_ID).run([])

if __name__ == '__main__':
    raise SystemExit(main())
