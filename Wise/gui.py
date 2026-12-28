#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install LibitinaOS from a trusted BuildTool IMG or Wise bundle using GTK 3."""

import argparse
import json
import math
import os
from pathlib import Path
from queue import Queue
import shutil
import subprocess
import sys
import tempfile
import time
from threading import Thread

import install as wise

THEME = 'DeletescapeUi-Dark'
os.environ['GTK_THEME'] = f'{THEME}:dark'

try:
    import gi

    gi.require_version('Gtk', '3.0')
    gi.require_version('Gdk', '3.0')
    gi.require_version('Handy', '1')
    from gi.repository import Gdk, Gio, GLib, Gtk, Handy
except (ImportError, ValueError) as error:
    raise SystemExit(f'Wise requires GTK 3 and PyGObject. Install python3-gi, gir1.2-gtk-3.0 and gir1.2-handy-1.\n{error}')


class InstallWizard(Gtk.Window):
    def __init__(self, work_dir, backup_dir, *, ota=False):
        super().__init__(title='Install LibitinaOS')
        self.set_default_size(680, 500)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.work_dir = work_dir
        self.backup_dir = backup_dir
        self.disks = {}
        self.running = False
        self.decision = None
        self.confirmation = ''
        self.progress_started = None
        self.restarting = False

        header = Gtk.HeaderBar(title='Install LibitinaOS', subtitle='Wise')
        header.set_show_close_button(True)
        self.set_titlebar(header)
        self.connect('delete-event', self.close_requested)
        self.connect('key-press-event', self.on_key_press)

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(layout)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        layout.pack_start(self.stack, True, True, 0)
        self.build_source_page()
        self.build_destination_page()
        self.log_buffer = Gtk.TextBuffer()
        self.log_end = self.log_buffer.create_mark(None, self.log_buffer.get_end_iter(), False)
        self.build_review_page()
        self.build_install_page()

        self.footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        layout.pack_start(self.footer, False, False, 0)
        self.footer.pack_start(Gtk.Separator(), False, False, 0)
        nav = Gtk.Box(spacing=8, border_width=12)
        self.footer.pack_start(nav, False, False, 0)
        self.step = Gtk.Label(xalign=0)
        nav.pack_start(self.step, True, True, 0)
        self.back = Gtk.Button(label='Back')
        self.back.connect('clicked', self.go_back)
        nav.pack_start(self.back, False, False, 0)
        self.next = Gtk.Button(label='Next')
        self.next.connect('clicked', self.go_next)
        nav.pack_start(self.next, False, False, 0)
        if ota:
            self.show_page('install')
            self.show_all()
            self.update_navigation()
            self.toggle_details()
            self.start_ota()
            return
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
        page = self.page('review', 'Review the partition plan')
        self.review_status = Gtk.Label(xalign=0, wrap=True)
        page.pack_start(self.review_status, False, False, 0)
        scroll, self.review_log = self.build_log_view()
        page.pack_start(scroll, True, True, 0)
        self.confirm_entry = Gtk.Entry()
        self.confirm_field = self.field(page, '_Confirmation', self.confirm_entry)
        self.confirm_entry.connect('changed', self.update_navigation)
        self.confirm_entry.connect('activate', lambda *_: self.go_next())

    def build_install_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, border_width=24)
        self.stack.add_named(page, 'install')
        clamp = Handy.Clamp(maximum_size=820, tightening_threshold=600)
        page.pack_start(clamp, True, True, 0)
        self.review_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                                      valign=Gtk.Align.CENTER)
        clamp.add(self.review_content)
        self.review_title = Gtk.Label(justify=Gtk.Justification.CENTER, wrap=True)
        self.review_content.pack_start(self.review_title, False, False, 0)
        self.status = Gtk.Label(justify=Gtk.Justification.CENTER, wrap=True)
        self.review_content.pack_start(self.status, False, False, 0)
        self.progress = Gtk.ProgressBar()
        self.review_content.pack_start(self.progress, False, False, 0)
        self.details_button = Gtk.ToggleButton(label='Show details', halign=Gtk.Align.CENTER)
        self.details_button.connect('toggled', self.toggle_details)
        self.review_content.pack_start(self.details_button, False, False, 0)
        self.log_scroll, self.log = self.build_log_view()
        self.review_content.pack_start(self.log_scroll, True, True, 0)

    def build_log_view(self):
        scroll = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN, min_content_height=120)
        log = Gtk.TextView(buffer=self.log_buffer, editable=False, cursor_visible=False,
                           monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                           left_margin=8, right_margin=8)
        scroll.add(log)
        return scroll, log

    def toggle_details(self, *_):
        expanded = self.details_button.get_active()
        self.details_button.set_label('Hide details' if expanded else 'Show details')
        self.log_scroll.set_visible(expanded)
        self.review_content.set_valign(Gtk.Align.FILL if expanded else Gtk.Align.CENTER)
        if expanded:
            self.log.scroll_mark_onscreen(self.log_end)

    def set_review_title(self, title):
        self.review_title.set_markup(
            f'<span size="xx-large">{GLib.markup_escape_text(title)}</span>')

    def set_busy(self, busy):
        self.progress.set_visible(busy)
        if busy:
            self.progress_started = time.monotonic()
            self.progress.set_fraction(0)
        else:
            self.progress_started = None

    def show_progress(self, stage, fraction, *, elapsed=None):
        if self.progress_started is None:
            return
        fraction = max(self.progress.get_fraction(), min(fraction, .99))
        self.progress.set_fraction(fraction)
        if elapsed is None:
            elapsed = time.monotonic() - self.progress_started
        if fraction < .25 or elapsed < 3:
            estimate = 'Estimating time remaining…'
        else:
            seconds = elapsed * (1 - fraction) / fraction
            minutes = math.ceil(seconds / 60)
            if seconds < 60:
                estimate = 'Less than a minute remaining'
            elif minutes == 1:
                estimate = 'About 1 minute remaining'
            else:
                estimate = f'About {minutes} minutes remaining'
        self.status.set_text(f'{stage}\n{estimate}')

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
        previous = self.stack.get_visible_child_name()
        self.stack.set_visible_child_name(name)
        if name == 'install':
            self.fullscreen()
        elif previous == 'install':
            self.unfullscreen()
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
        self.footer.set_visible(page != 'install')
        if page == 'install':
            return
        if page == 'source':
            label, step = 'Next', 'Step 1 of 4'
            ready = bool(self.windows_path.get_text().strip() if self.using_windows()
                         else self.file.get_filename())
            back = False
        elif page == 'destination':
            label, step = 'Review', 'Step 2 of 4'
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
        elif page == 'review':
            step = 'Step 3 of 4'
            label = 'Update' if self.confirmation.startswith('UPDATE ') else 'Install'
            if not self.running:
                label = 'Close'
            ready = not self.running or (self.decision is not None
                                         and self.confirm_entry.get_text().strip() == self.confirmation)
            back = self.decision is not None or not self.running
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
            self.review_status.set_text('Cancelling review…')
            self.respond(False)
        elif page == 'review' and not self.running:
            self.show_page('destination')

    def go_next(self, *_):
        page = self.stack.get_visible_child_name()
        if page == 'source':
            self.show_page('destination')
            self.refresh_disks()
        elif page == 'destination':
            self.start_review()
        elif page == 'review' and self.decision is not None:
            if self.confirm_entry.get_text().strip() == self.confirmation:
                self.set_review_title('Updating LibitinaOS…' if self.confirmation.startswith('UPDATE ')
                                      else 'Installing LibitinaOS…')
                self.status.set_text('Preparing…\nEstimating time remaining…')
                self.details_button.set_active(False)
                self.set_busy(True)
                self.show_page('install')
                self.respond(True)
        elif not self.running:
            self.close()

    def start_ota(self):
        self.running = True
        self.confirmation = 'UPDATE OTA'
        self.set_review_title('Updating LibitinaOS…')
        self.status.set_text('Preparing…\nEstimating time remaining…')
        self.set_busy(True)
        request = {'mode': 'ota', 'work_dir': str(self.work_dir.resolve())}
        Thread(target=self.install, args=(request,)).start()

    def start_review(self):
        image = self.windows_path.get_text() if self.using_windows() else self.file.get_filename()
        partition = self.partition.get_active_id() if self.using_windows() else None
        disk = self.disk.get_active_id()
        _, identity = self.disks[disk]
        mode = self.mode.get_active_id()
        self.running = True
        self.confirmation = ''
        self.log_buffer.set_text('')
        self.review_status.set_text('Checking the partition plan…' if os.geteuid() == 0
                                    else 'Waiting for authorization and checking the partition plan…')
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
                            elif event['event'] == 'progress':
                                GLib.idle_add(self.show_progress, event['stage'], event['fraction'])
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
        if self.stack.get_visible_child_name() == 'review':
            self.review_log.scroll_mark_onscreen(self.log_end)
        else:
            self.log.scroll_mark_onscreen(self.log_end)

    def show_confirmation(self, disk, action, decision):
        self.decision = decision
        self.confirmation = f'{action} {disk}'
        if action == 'REPLACE':
            message = f'All partitions on {disk} will be erased.'
        elif action == 'UPDATE':
            message = (f'Wise will update {disk} and reset its system overlay. Personal files '
                       'and whitelisted settings will be kept.')
        else:
            message = f'LibitinaOS will be installed in unallocated space on {disk}.'
        self.review_status.set_text(f'{message} Type {self.confirmation} to continue.')
        self.confirm_entry.set_text('')
        self.update_navigation()
        self.confirm_entry.grab_focus()

    def respond(self, approved):
        decision = self.decision
        self.decision = None
        self.update_navigation()
        decision.put(approved)

    def finish(self, result, *, preview=False):
        self.running = False
        if result == 'done':
            self.progress.set_fraction(1)
        self.set_busy(False)
        if result == 'cancelled':
            self.show_page('destination')
            return
        if self.stack.get_visible_child_name() == 'review':
            self.review_status.set_text('Wise could not prepare the partition plan. See the details below.')
        elif result == 'done':
            action = 'Update' if self.confirmation.startswith('UPDATE ') else 'Installation'
            self.set_review_title(f'{action} complete')
            self.details_button.set_active(False)
            self.schedule_restart(preview=preview)
        else:
            action = 'Update' if self.confirmation.startswith('UPDATE ') else 'Installation'
            self.set_review_title(f'{action} failed!')
            self.status.set_text('Force restart your system, then try again. See the error below.')
            self.details_button.set_active(True)
        self.update_navigation()

    def schedule_restart(self, *, preview=False):
        self.restarting = not preview
        deadline = time.monotonic() + 10
        self.status.set_text('Restarting in 10 seconds…')

        def tick():
            seconds = math.ceil(deadline - time.monotonic())
            if seconds > 0:
                unit = 'second' if seconds == 1 else 'seconds'
                self.status.set_text(f'Restarting in {seconds} {unit}…')
                return GLib.SOURCE_CONTINUE
            self.status.set_text('Restarting…')
            if preview:
                return GLib.SOURCE_REMOVE
            try:
                reboot = Gio.Subprocess.new(
                    ['systemctl', 'reboot'], Gio.SubprocessFlags.STDERR_PIPE)
                reboot.communicate_utf8_async(None, None, self.restart_finished)
            except GLib.Error as error:
                self.restart_failed(str(error))
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(1000, tick)

    def restart_finished(self, process, result):
        try:
            _, _, stderr = process.communicate_utf8_finish(result)
            if not process.get_successful():
                self.restart_failed((stderr or '').strip() or 'The reboot request failed.')
        except GLib.Error as error:
            self.restart_failed(str(error))

    def restart_failed(self, detail):
        self.restarting = False
        self.status.set_text('Automatic restart failed. Press Esc to exit Wise and restart manually.')
        self.append_output(detail)
        self.details_button.set_active(True)

    def preview_install(self):
        install_stages = (
            wise.INSTALL_PREPARE, wise.INSTALL_PARTITION, ('Installing fat', .20),
            ('Installing system', .245), ('Installing recovery', .29), ('Installing home', .335),
            wise.INSTALL_EXTRACT, wise.INSTALL_BOOT, wise.INSTALL_VERIFY,
        )
        update_stages = (
            wise.UPDATE_PREPARE, wise.UPDATE_HOME, wise.UPDATE_SAVE, wise.UPDATE_SYSTEM,
            wise.UPDATE_CONFIGURE, wise.UPDATE_RECOVERY, wise.UPDATE_FINISH,
        )

        def frames():
            for update, stages in ((False, install_stages), (True, update_stages)):
                self.confirmation = 'UPDATE preview' if update else 'INSTALL preview'
                title = 'Updating LibitinaOS…' if update else 'Installing LibitinaOS…'
                for result in ('failed', 'done'):
                    self.set_review_title(title)
                    self.log_buffer.set_text('')
                    self.details_button.set_active(False)
                    self.toggle_details()
                    self.set_busy(True)
                    for index, (label, start, *end) in enumerate(stages):
                        self.append_output(f'{label}…')
                        if index == 2:
                            self.details_button.set_active(True)
                        self.show_progress(label, start, elapsed=20 + start * 140)
                        yield 2
                        if end:
                            for portion in (.3, .6, .9):
                                fraction = start + (end[0] - start) * portion
                                self.show_progress(label, fraction, elapsed=20 + fraction * 140)
                                yield 1
                            if result == 'failed':
                                self.append_output('Installer command exited with status 1.')
                                break
                    self.finish(result, preview=True)
                    yield 11 if result == 'done' else 4

        playback = frames()
        timer = None

        def advance():
            nonlocal timer
            delay = next(playback, None)
            timer = GLib.timeout_add(delay * 1000, advance) if delay is not None else None
            return GLib.SOURCE_REMOVE

        def stop(*_):
            if timer is not None:
                GLib.source_remove(timer)
            self.set_busy(False)

        self.show_page('install')
        advance()
        self.connect('destroy', stop)

    def on_key_press(self, _window, event):
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        if event.keyval == Gdk.KEY_F10 and modifiers == Gdk.ModifierType.SHIFT_MASK:
            try:
                subprocess.Popen(['foot'], start_new_session=True)
            except OSError as error:
                dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                           message_type=Gtk.MessageType.ERROR,
                                           buttons=Gtk.ButtonsType.CLOSE,
                                           text='Could not open Foot')
                dialog.format_secondary_text(str(error))
                dialog.connect('response', lambda widget, *_: widget.destroy())
                dialog.show()
            return True
        if event.keyval != Gdk.KEY_Escape or self.stack.get_visible_child_name() != 'install':
            return False
        if not self.running and not self.restarting:
            self.close()
        return True

    def close_requested(self, *_):
        if self.decision is not None:
            self.go_back()
        return self.running or self.restarting


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir', type=Path, default=Path('/var/tmp'),
                        help='scratch space for the RecoveryOS rebuild')
    parser.add_argument('--backup-dir', type=Path, default=Path('/var/tmp'),
                        help='parent directory for partition table backups')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--ota', action='store_true',
                      help='automatically update from the home partition in RecoveryOS')
    mode.add_argument('--test-step-4', action='store_true',
                        help='cycle through fullscreen install and update states without touching disks')
    args = parser.parse_args()
    if not Gtk.init_check([])[0]:
        message = 'Could not open a GTK display in this session.'
        if os.environ.get('SUDO_USER'):
            message += ' Launch Wise from your desktop session without sudo.'
        parser.exit(1, message + '\n')
    Handy.init()
    settings = Gtk.Settings.get_default()
    settings.set_property('gtk-theme-name', THEME)
    settings.set_property('gtk-application-prefer-dark-theme', True)
    bundled_css = (Path(__file__).resolve().parents[1]
                   / 'Applications/Internal/Global/DeletescapeUiThemeInstall/themes'
                   / THEME / 'gtk-3.0/gtk-dark.css')
    if bundled_css.is_file():
        provider = Gtk.CssProvider()
        provider.load_from_path(str(bundled_css))
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    window = InstallWizard(args.work_dir, args.backup_dir, ota=args.ota)
    if args.test_step_4:
        window.preview_install()
    window.connect('destroy', Gtk.main_quit)
    Gtk.main()


if __name__ == '__main__':
    main()
