#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install LibitinaOS from a trusted BuildTool IMG or Wise bundle using GTK 3."""

import argparse
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import subprocess
import sys
import tempfile
from threading import Thread

import install as wise

try:
    import gi

    gi.require_version('Gtk', '3.0')
    from gi.repository import GLib, Gtk
except (ImportError, ValueError) as error:
    raise SystemExit(f'Wise requires GTK 3 and PyGObject. Install python3-gi and gir1.2-gtk-3.0.\n{error}')


class InstallWizard(Gtk.Window):
    def __init__(self, work_dir, backup_dir):
        super().__init__(title='Install LibitinaOS')
        self.set_default_size(680, 500)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.work_dir = work_dir
        self.backup_dir = backup_dir
        self.disks = {}
        self.running = False
        self.decision = None
        self.confirmation = ''
        self.approved = False

        header = Gtk.HeaderBar(title='Install LibitinaOS', subtitle='Wise')
        header.set_show_close_button(True)
        self.set_titlebar(header)
        self.connect('delete-event', self.close_requested)

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(layout)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        layout.pack_start(self.stack, True, True, 0)
        self.build_source_page()
        self.build_destination_page()
        self.build_review_page()

        layout.pack_start(Gtk.Separator(), False, False, 0)
        nav = Gtk.Box(spacing=8, border_width=12)
        layout.pack_start(nav, False, False, 0)
        self.step = Gtk.Label(xalign=0)
        nav.pack_start(self.step, True, True, 0)
        self.back = Gtk.Button(label='Back')
        self.back.connect('clicked', self.go_back)
        nav.pack_start(self.back, False, False, 0)
        self.next = Gtk.Button(label='Next')
        self.next.connect('clicked', self.go_next)
        nav.pack_start(self.next, False, False, 0)
        self.show_all()
        bundled = wise.bundled_image()
        if bundled is not None:
            self.file.set_filename(str(bundled))
        self.show_page('source')

    def page(self, name, title):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=20)
        heading = Gtk.Label(xalign=0)
        heading.set_markup(f'<span size="x-large" weight="bold">{title}</span>')
        page.pack_start(heading, False, False, 0)
        self.stack.add_named(page, name)
        return page

    def field(self, page, label, widget, *, mnemonic_widget=None):
        caption = Gtk.Label.new_with_mnemonic(label)
        caption.set_xalign(0)
        caption.set_mnemonic_widget(mnemonic_widget or widget)
        field = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        field.pack_start(caption, False, False, 0)
        field.pack_start(widget, False, False, 0)
        page.pack_start(field, False, False, 0)
        return field

    def build_source_page(self):
        page = self.page('source', 'Choose the installation image')
        self.source_type = Gtk.ComboBoxText()
        self.source_type.append('file', 'Local image or archive bundle')
        self.source_type.append('windows', 'Image or bundle on a Windows partition')
        self.source_type.set_active_id('file')
        self.field(page, 'Image _source', self.source_type)
        self.file = Gtk.FileChooserButton(title='Choose a trusted BuildTool IMG or Wise bundle',
                                          action=Gtk.FileChooserAction.OPEN)
        images = Gtk.FileFilter()
        images.set_name('BuildTool images and Wise bundles')
        images.add_pattern('*.[iI][mM][gG]')
        images.add_pattern('system.tar.gz')
        images.add_pattern('libitina-info')
        self.file.add_filter(images)
        self.file_field = self.field(page, 'BuildTool _image or bundle', self.file)
        self.windows_path = Gtk.Entry(placeholder_text='Users/Name/Downloads/libitina.img')
        self.windows_field = self.field(page, 'Image _path relative to the Windows partition',
                                        self.windows_path)
        self.source_type.connect('changed', self.source_changed)
        self.file.connect('file-set', self.update_navigation)
        self.windows_path.connect('changed', self.update_navigation)

    def build_destination_page(self):
        page = self.page('destination', 'Choose the destination')
        disk_row = Gtk.Box(spacing=8)
        self.disk = Gtk.ComboBoxText()
        disk_row.pack_start(self.disk, True, True, 0)
        refresh = Gtk.Button(label='Refresh')
        refresh.connect('clicked', self.refresh_disks)
        disk_row.pack_start(refresh, False, False, 0)
        self.field(page, 'Target _disk', disk_row, mnemonic_widget=self.disk)
        self.partition = Gtk.ComboBoxText()
        self.partition_field = self.field(page, 'Windows source _partition', self.partition)
        self.mode = Gtk.ComboBoxText()
        self.mode.append('free', 'Install into unallocated space')
        self.mode.append('replace', 'Erase disk and install')
        self.mode.append('update', 'Update an existing rootless installation')
        self.mode.set_active_id('free')
        self.field(page, 'Installation _mode', self.mode)
        self.destination_notice = Gtk.Label(xalign=0, wrap=True)
        page.pack_start(self.destination_notice, False, False, 0)
        self.disk.connect('changed', self.disk_changed)
        self.partition.connect('changed', self.update_navigation)
        self.mode.connect('changed', self.update_navigation)

    def build_review_page(self):
        page = self.page('review', 'Installation')
        status = Gtk.Box(spacing=8)
        self.spinner = Gtk.Spinner()
        status.pack_start(self.spinner, False, False, 0)
        self.status = Gtk.Label(xalign=0, wrap=True)
        status.pack_start(self.status, True, True, 0)
        page.pack_start(status, False, False, 0)
        scroll = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        self.log = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=8, right_margin=8)
        self.log_buffer = self.log.get_buffer()
        self.log_end = self.log_buffer.create_mark(None, self.log_buffer.get_end_iter(), False)
        scroll.add(self.log)
        page.pack_start(scroll, True, True, 0)
        self.confirm_entry = Gtk.Entry()
        self.confirm_field = self.field(page, '_Confirmation', self.confirm_entry)
        self.confirm_entry.connect('changed', self.update_navigation)

    def using_windows(self):
        return self.source_type.get_active_id() == 'windows'

    def source_changed(self, *_):
        windows = self.using_windows()
        self.file_field.set_visible(not windows)
        self.windows_field.set_visible(windows)
        self.partition_field.set_visible(windows)
        self.mode.set_sensitive(not windows)
        if windows:
            self.mode.set_active_id('free')
        self.update_navigation()

    def show_page(self, name):
        self.stack.set_visible_child_name(name)
        self.source_changed()

    def refresh_disks(self, *_):
        previous = self.disk.get_active_id()
        self.disks.clear()
        self.disk.remove_all()
        try:
            for disk in wise.block_devices():
                if disk['type'] != 'disk' or disk['ro'] or not disk['size']:
                    continue
                path = disk['path']
                try:
                    identity = wise.disk_identity(disk)
                except (wise.InstallError, OSError):
                    continue
                self.disks[path] = disk, identity
                model = (disk.get('model') or '').strip()
                label = f'{path}  ·  {disk["size"] / 1024**3:.2f} GiB'
                if model:
                    label += f'  ·  {model}'
                self.disk.append(path, label)
        except (wise.InstallError, OSError, ValueError, KeyError) as error:
            self.destination_notice.set_text(str(error))
            return
        if previous in self.disks:
            self.disk.set_active_id(previous)
        else:
            self.disk_changed()

    def disk_changed(self, *_):
        path = self.disk.get_active_id()
        self.partition.remove_all()
        if path is not None:
            disk, _ = self.disks[path]
            for device in wise.walk(disk):
                if device['type'] == 'part':
                    self.partition.append(device['path'], device['path'])
        self.update_navigation()

    def update_navigation(self, *_):
        page = self.stack.get_visible_child_name()
        self.confirm_field.set_visible(self.decision is not None)
        if page == 'source':
            label, step = 'Next', 'Step 1 of 3'
            ready = bool(self.windows_path.get_text().strip() if self.using_windows()
                         else self.file.get_filename())
            back = False
        elif page == 'destination':
            label, step = 'Review', 'Step 2 of 3'
            disk = self.disk.get_active_id()
            ready = bool(disk and (not self.using_windows() or self.partition.get_active_id()))
            back = True
            if not self.disks:
                notice = 'No unused writable disks found. Unmount the target disk and refresh.'
            elif self.using_windows():
                notice = 'Select the existing NTFS partition that contains the image.'
            elif self.mode.get_active_id() == 'replace':
                notice = 'Installing in this mode erases every partition on the selected disk.'
            elif self.mode.get_active_id() == 'update':
                notice = ('Wise keeps personal files and essential settings, and removes other '
                          'changes from the system overlay.')
            else:
                notice = 'Wise uses contiguous unallocated space and keeps existing partitions.'
            self.destination_notice.set_text(notice)
        else:
            step = 'Step 3 of 3'
            label = 'Close'
            if self.running:
                label = 'Update' if self.confirmation.startswith('UPDATE ') else 'Install'
            ready = not self.running or (self.decision is not None
                                         and self.confirm_entry.get_text().strip() == self.confirmation)
            back = self.decision is not None or (not self.running and not self.approved)
        self.step.set_text(step)
        self.back.set_sensitive(back)
        self.next.set_label(label)
        self.next.set_sensitive(ready)
        style = self.next.get_style_context()
        style.remove_class('suggested-action')
        style.remove_class('destructive-action')
        if self.decision is not None and self.confirmation.startswith('REPLACE '):
            style.add_class('destructive-action')
        else:
            style.add_class('suggested-action')

    def go_back(self, *_):
        page = self.stack.get_visible_child_name()
        if page == 'destination':
            self.show_page('source')
        elif self.decision is not None:
            self.status.set_text('Cancelling review…')
            self.respond(False)
        elif not self.running and not self.approved:
            self.show_page('destination')

    def go_next(self, *_):
        page = self.stack.get_visible_child_name()
        if page == 'source':
            self.show_page('destination')
            self.refresh_disks()
        elif page == 'destination':
            self.start_review()
        elif self.decision is not None:
            if self.confirm_entry.get_text().strip() == self.confirmation:
                self.approved = True
                self.status.set_text('Updating LibitinaOS…' if self.confirmation.startswith('UPDATE ')
                                     else 'Installing LibitinaOS…')
                self.spinner.start()
                self.respond(True)
        elif not self.running:
            self.close()

    def start_review(self):
        image = self.windows_path.get_text() if self.using_windows() else self.file.get_filename()
        partition = self.partition.get_active_id() if self.using_windows() else None
        disk = self.disk.get_active_id()
        _, identity = self.disks[disk]
        mode = self.mode.get_active_id()
        self.running = True
        self.approved = False
        self.confirmation = ''
        self.log_buffer.set_text('')
        self.status.set_text('Checking the partition plan…' if os.geteuid() == 0
                             else 'Waiting for authorization and checking the partition plan…')
        self.spinner.start()
        self.show_page('review')
        request = {'image': image, 'partition': partition, 'disk': disk, 'identity': identity,
                   'mode': mode, 'work_dir': str(self.work_dir.resolve()),
                   'backup_dir': str(self.backup_dir.resolve())}
        Thread(target=self.install, args=(request,)).start()

    def install(self, request):
        worker = Path(__file__).with_name('gui_worker.py').resolve()
        command = [sys.executable, str(worker)]
        status = 'failed'
        try:
            if os.geteuid() != 0:
                pkexec = shutil.which('pkexec')
                if not pkexec:
                    raise wise.InstallError('PolicyKit authorization requires pkexec.')
                command.insert(0, pkexec)
            with tempfile.TemporaryFile(mode='w+t', encoding='utf-8') as errors:
                with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=errors, text=True, encoding='utf-8') as process:
                    try:
                        process.stdin.write(json.dumps(request) + '\n')
                        process.stdin.flush()
                        for line in process.stdout:
                            event = json.loads(line)
                            if event['event'] == 'output':
                                self.queue_output(event['message'])
                            elif event['event'] == 'review':
                                decision = Queue(maxsize=1)
                                GLib.idle_add(self.show_confirmation, event['disk'],
                                              event['action'], decision)
                                process.stdin.write('approve\n' if decision.get() else 'cancel\n')
                                process.stdin.flush()
                            elif event['event'] == 'result':
                                status = event['status']
                    finally:
                        try:
                            process.stdin.close()
                        except BrokenPipeError:
                            pass
                if process.returncode:
                    errors.seek(0)
                    detail = errors.read().strip()
                    if process.returncode == 126:
                        detail = 'Authorization was cancelled.'
                    raise wise.InstallError(detail or f'Installer exited with status {process.returncode}.')
        except (wise.InstallError, OSError, ValueError, KeyError) as error:
            self.queue_output(str(error))
            status = 'failed'
        GLib.idle_add(self.finish, status)

    def queue_output(self, message):
        GLib.idle_add(self.append_output, message)

    def append_output(self, message):
        self.log_buffer.insert(self.log_buffer.get_end_iter(), message.replace('\r\n', '\n')
                               .replace('\r', '\n') + '\n')
        self.log.scroll_mark_onscreen(self.log_end)

    def show_confirmation(self, disk, action, decision):
        self.spinner.stop()
        self.decision = decision
        self.confirmation = f'{action} {disk}'
        if action == 'REPLACE':
            message = f'All partitions on {disk} will be erased.'
        elif action == 'UPDATE':
            message = (f'Wise will update {disk} and reset its system overlay. Personal files '
                       'and whitelisted settings will be kept.')
        else:
            message = f'LibitinaOS will be installed in unallocated space on {disk}.'
        self.status.set_text(f'{message} Type {self.confirmation} to continue.')
        self.confirm_entry.set_text('')
        self.update_navigation()
        self.confirm_entry.grab_focus()

    def respond(self, approved):
        decision = self.decision
        self.decision = None
        self.update_navigation()
        decision.put(approved)

    def finish(self, result):
        self.running = False
        self.spinner.stop()
        if result == 'cancelled':
            self.show_page('destination')
            return
        if result == 'done':
            action = 'Update' if self.confirmation.startswith('UPDATE ') else 'Installation'
            self.status.set_text(f'{action} complete. Reboot and select LibitinaOS in the boot menu.')
        else:
            self.status.set_text('Wise stopped. See the details below.')
        self.update_navigation()

    def close_requested(self, *_):
        if self.decision is not None:
            self.go_back()
        return self.running


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir', type=Path, default=Path('/var/tmp'),
                        help='scratch space for the RecoveryOS rebuild')
    parser.add_argument('--backup-dir', type=Path, default=Path('/var/tmp'),
                        help='parent directory for partition table backups')
    args = parser.parse_args()
    if not Gtk.init_check([])[0]:
        message = 'Could not open a GTK display in this session.'
        if os.environ.get('SUDO_USER'):
            message += ' Launch Wise from your desktop session without sudo.'
        parser.exit(1, message + '\n')
    window = InstallWizard(args.work_dir, args.backup_dir)
    window.connect('destroy', Gtk.main_quit)
    Gtk.main()


if __name__ == '__main__':
    main()
