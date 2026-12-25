#!/usr/bin/env python3
import os
import sys
import shutil
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def hardware_ids():
    ids = set()
    for path in ('/sys/firmware/devicetree/base/compatible', '/proc/device-tree/compatible'):
        try:
            ids.update(x.decode(errors='replace') for x in Path(path).read_bytes().split(b'\0') if x)
        except OSError:
            pass
    for name in ('product_name', 'board_name', 'product_family'):
        try:
            value = (Path('/sys/class/dmi/id') / name).read_text().strip()
            if value:
                ids.add(value)
        except OSError:
            pass
    return ids


def discover():
    patches = {}
    for scope in sorted(ROOT.iterdir()):
        if not scope.is_dir() or scope.name.startswith('.'):
            continue
        for patch in sorted(scope.iterdir()):
            if patch.is_dir() and (patch / 'metadata').is_dir() and ((patch / 'script.sh').is_file() or (patch / 'fs_overlay').is_dir()):
                patches[f'{scope.name}/{patch.name}'] = patch
    return patches


def metadata(path, name, default):
    try:
        return (path / 'metadata' / name).read_text(encoding='utf-8').strip() or default
    except OSError:
        return default


def apply_patches(keys):
    if os.geteuid() != 0:
        raise RuntimeError('Root privileges required')
    patches = discover()
    if not keys or any(key not in patches for key in keys):
        raise RuntimeError('Invalid patch selection')
    for key in keys:
        patch = patches[key]
        print(f'\n=== {key} ===', flush=True)
        overlay = patch / 'fs_overlay'
        if overlay.is_dir():
            print('Applying filesystem overlay...', flush=True)
            subprocess.run(['/usr/bin/cp', '-a', '--no-preserve=ownership', '--', str(overlay) + '/.', '/'], check=True)
        script = patch / 'script.sh'
        if script.is_file():
            print('Running script.sh...', flush=True)
            subprocess.run(['/bin/bash', str(script)], cwd=patch, check=True)
        print('Patch completed.', flush=True)


if len(sys.argv) > 1 and sys.argv[1] == '--apply':
    try:
        apply_patches(sys.argv[2:])
    except Exception as exc:
        print(f'ERROR: {exc}', flush=True)
        sys.exit(1)
    sys.exit(0)

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib


class Window(Gtk.Window):
    def __init__(self):
        super().__init__(title='System Patcher')
        self.set_default_size(850, 620)
        self.set_border_width(14)
        self.patches = discover()
        self.ids = hardware_ids()
        self.selected = set()
        self.busy = False
        self.connect('delete-event', self.on_close)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(box)
        title = Gtk.Label()
        title.set_markup('<big><b>System Patcher</b></big>')
        title.set_xalign(0)
        box.pack_start(title, False, False, 0)
        label = Gtk.Label(label='Detected hardware: ' + (', '.join(sorted(self.ids)) or 'Unknown'))
        label.set_xalign(0)
        label.set_line_wrap(True)
        label.set_selectable(True)
        box.pack_start(label, False, False, 0)
        self.scope = Gtk.ComboBoxText()
        self.scope.append('mine', 'My system (hardware-specific)')
        self.scope.append('all', 'All systems (universal patches)')
        for scope in sorted({key.split('/')[0] for key in self.patches} - {'all'}):
            self.scope.append('other:' + scope, 'Other system: ' + scope)
        box.pack_start(self.scope, False, False, 0)
        self.store = Gtk.ListStore(bool, str, str, str)
        tree = Gtk.TreeView(model=self.store)
        toggle = Gtk.CellRendererToggle()
        toggle.connect('toggled', self.toggle)
        tree.append_column(Gtk.TreeViewColumn('Apply', toggle, active=0))
        for title, index in [('Patch', 1), ('Description', 2)]:
            renderer = Gtk.CellRendererText()
            renderer.set_property('wrap-width', 320 if index == 2 else 220)
            renderer.set_property('wrap-mode', 2)
            col = Gtk.TreeViewColumn(title, renderer, text=index)
            col.set_resizable(True)
            tree.append_column(col)
        scroll = Gtk.ScrolledWindow()
        scroll.add(tree)
        box.pack_start(scroll, True, True, 0)
        self.tree = tree
        self.status = Gtk.Label(xalign=0)
        box.pack_start(self.status, False, False, 0)
        self.button = Gtk.Button(label='Apply selected patches')
        self.button.get_style_context().add_class('suggested-action')
        self.button.connect('clicked', self.apply)
        box.pack_start(self.button, False, False, 0)
        self.log = Gtk.TextView(editable=False, monospace=True, cursor_visible=False)
        logscroll = Gtk.ScrolledWindow()
        logscroll.set_min_content_height(180)
        logscroll.add(self.log)
        box.pack_start(logscroll, True, True, 0)
        self.scope.connect('changed', self.refresh)
        self.scope.set_active_id('mine' if any(k.split('/')[0] in self.ids for k in self.patches) else 'all')

    def on_close(self, *_):
        if self.busy:
            return True
        Gtk.main_quit()
        return False

    def refresh(self, *_):
        self.store.clear()
        scope = self.scope.get_active_id()
        for key, path in self.patches.items():
            group = key.split('/')[0]
            if (scope == 'mine' and group in self.ids) or scope == 'all' and group == 'all' or scope == 'other:' + group:
                self.store.append([key in self.selected, metadata(path, 'display_name', path.name), metadata(path, 'description', 'No description'), key])
        self.update_status()

    def toggle(self, _, row):
        if self.busy:
            return
        item = self.store[row]
        item[0] = not item[0]
        if item[0]:
            self.selected.add(item[3])
        else:
            self.selected.discard(item[3])
        self.update_status()

    def update_status(self):
        self.status.set_text(f'{len(self.store)} available in this category | {len(self.selected)} selected across all categories')
        self.button.set_sensitive(bool(self.selected) and not self.busy)

    def append(self, text):
        buf = self.log.get_buffer()
        buf.insert(buf.get_end_iter(), text)
        self.log.scroll_to_iter(buf.get_end_iter(), 0, False, 0, 0)
        return False

    def apply(self, *_):
        keys = sorted(self.selected, key=lambda k: (not k.startswith('all/'), k))
        foreign = [k for k in keys if k.split('/')[0] not in self.ids | {'all'}]
        message = 'These patches will modify the live system as root. Existing files may be overwritten. Only apply trusted patches. No automatic rollback is provided.\n\n' + '\n'.join(keys)
        if foreign:
            message += '\n\nWARNING: Some patches do not match detected hardware.'
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.OK_CANCEL, text='Apply selected patches?')
        dialog.format_secondary_text(message)
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return
        self.busy = True
        self.scope.set_sensitive(False)
        self.tree.set_sensitive(False)
        self.update_status()
        self.log.get_buffer().set_text('')
        threading.Thread(target=self.worker, args=(keys,), daemon=True).start()

    def worker(self, keys):
        command = [sys.executable, '-u', str(Path(__file__).resolve()), '--apply', *keys]
        if os.geteuid() != 0:
            command.insert(0, 'pkexec')
        try:
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace') as proc:
                for line in proc.stdout:
                    GLib.idle_add(self.append, line)
                result = proc.wait()
            GLib.idle_add(self.finish, result)
        except OSError as exc:
            GLib.idle_add(self.append, f'ERROR: {exc}\n')
            GLib.idle_add(self.finish, 1)

    def finish(self, result):
        self.busy = False
        self.scope.set_sensitive(True)
        self.tree.set_sensitive(True)
        self.append('\nAll patches completed successfully.\n' if result == 0 else f'\nInstallation stopped (exit {result}). Earlier changes may remain.\n')
        if result == 0:
            self.selected.clear()
        self.refresh()
        return False


if __name__ == '__main__':
    window = Window()
    window.show_all()
    Gtk.main()
