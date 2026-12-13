# SPDX-License-Identifier: GPL-3.0-or-later
"""GTK authentication agent for the current Yui login session."""

import os
import pwd
import signal
import sys

try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Polkit", "1.0")
    gi.require_version("PolkitAgent", "1.0")
except (ImportError, ValueError) as exc:
    if __name__ != "__main__":
        raise
    print(f"Yui Polkit agent: {exc}", file=sys.stderr)
    raise SystemExit(0) from None

from gi.repository import Gio, GLib, Gtk, Polkit, PolkitAgent


def auth_error(code, message):
    return GLib.Error.new_literal(Polkit.Error.quark(), message, code)


def username(identity):
    uid = identity.get_uid()
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


class AuthenticationPrompt:
    def __init__(self, agent, task, message, identities, cookie):
        self.agent = agent
        self.task = task
        self.identities = identities
        self.cookie = cookie
        self.session = None
        self.finished = False
        self.cancel_handler = 0

        self.dialog = Gtk.Dialog(title="Authentication required", modal=True)
        self.dialog.set_default_size(400, -1)
        self.dialog.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        self.accept = self.dialog.add_button("_Authenticate", Gtk.ResponseType.OK)
        self.dialog.set_default_response(Gtk.ResponseType.OK)
        self.dialog.connect("response", self.on_response)
        content = self.dialog.get_content_area()
        content.set_border_width(16)
        content.set_spacing(10)
        description = Gtk.Label(label=message, wrap=True, xalign=0)
        description.set_max_width_chars(52)
        content.pack_start(description, False, False, 0)

        self.accounts = Gtk.ComboBoxText()
        selected = 0
        for index, identity in enumerate(identities):
            self.accounts.append_text(username(identity))
            if identity.get_uid() == os.getuid():
                selected = index
        self.accounts.set_active(selected)
        self.accounts.connect("changed", self.start_session)
        content.pack_start(self.accounts, False, False, 0)

        self.question = Gtk.Label(xalign=0, wrap=True)
        content.pack_start(self.question, False, False, 0)
        self.entry = Gtk.Entry(visibility=False, activates_default=True)
        self.question.set_mnemonic_widget(self.entry)
        content.pack_start(self.entry, False, False, 0)
        self.status = Gtk.Label(xalign=0, wrap=True)
        content.pack_start(self.status, False, False, 0)

    def start(self):
        cancellable = self.task.get_cancellable()
        if cancellable is not None:
            # Marshal cancellation into GTK and disconnect outside the signal.
            self.cancel_handler = cancellable.connect(lambda *_: GLib.idle_add(self.cancel))
            if cancellable.is_cancelled():
                self.cancel()
                return
        self.dialog.show_all()
        self.start_session()
        self.dialog.present()

    def start_session(self, *_args):
        self.stop_session()
        self.status.set_text("")
        self.question.set_text("")
        self.entry.set_text("")
        self.entry.set_sensitive(False)
        self.accept.set_label("_Authenticate")
        self.accept.set_sensitive(False)
        identity = self.identities[self.accounts.get_active()]
        self.session = PolkitAgent.Session.new(identity, self.cookie)
        self.session.connect("request", self.on_request)
        self.session.connect("show-info", self.on_status)
        self.session.connect("show-error", self.on_status)
        self.session.connect("completed", self.on_completed)
        self.session.initiate()

    def on_request(self, session, prompt, echo_on):
        if session is self.session:
            self.question.set_text(prompt)
            self.entry.set_visibility(echo_on)
            self.entry.set_sensitive(True)
            self.accept.set_sensitive(True)
            self.entry.grab_focus()

    def on_status(self, session, message):
        if session is self.session:
            self.status.set_text(message)

    def on_response(self, _dialog, response):
        if response != Gtk.ResponseType.OK:
            self.cancel()
        elif self.session is None:
            self.start_session()
        elif self.entry.get_sensitive():
            secret = self.entry.get_text()
            self.entry.set_text("")
            self.entry.set_sensitive(False)
            self.accept.set_sensitive(False)
            self.session.response(secret)

    def on_completed(self, session, authenticated):
        if session is not self.session:
            return
        self.session = None
        if authenticated:
            self.finish()
        else:
            self.entry.set_text("")
            self.entry.set_sensitive(False)
            self.question.set_text("")
            if not self.status.get_text():
                self.status.set_text("Authentication failed.")
            self.accept.set_label("_Try Again")
            self.accept.set_sensitive(True)

    def stop_session(self):
        session, self.session = self.session, None
        if session is not None:
            session.cancel()

    def cancel(self):
        self.finish(auth_error(Polkit.Error.CANCELLED, "Authentication cancelled"))

    def finish(self, error=None):
        if self.finished:
            return
        self.finished = True
        if self.cancel_handler:
            self.task.get_cancellable().disconnect(self.cancel_handler)
        self.stop_session()
        self.entry.set_text("")
        self.dialog.destroy()
        self.agent.prompt = None
        if error is None:
            self.task.return_boolean(True)
        else:
            self.task.return_error(error)


class Agent(PolkitAgent.Listener):
    def __init__(self):
        super().__init__()
        self.prompt = None

    def do_initiate_authentication(self, _action_id, message, _icon, _details,
                                   cookie, identities, cancellable, callback, data):
        task = Gio.Task.new(self, cancellable, callback, data)
        if task.return_error_if_cancelled():
            return
        users = [identity for identity in identities if isinstance(identity, Polkit.UnixUser)]
        if not users:
            task.return_error(auth_error(Polkit.Error.NOT_SUPPORTED, "No user accounts to authenticate"))
        elif self.prompt is not None:
            task.return_error(auth_error(Polkit.Error.FAILED, "Another authentication request is active"))
        else:
            self.prompt = AuthenticationPrompt(self, task, message, users, cookie)
            self.prompt.start()

    def do_initiate_authentication_finish(self, result):
        return result.propagate_boolean()


def main():
    if not Gtk.init_check()[0]:
        print("Yui Polkit agent: no GTK display", file=sys.stderr)
        return 0
    agent = Agent()
    try:
        subject = Polkit.UnixSession.new_for_process_sync(os.getpid(), None)
        registration = agent.register(0, subject, "/org/libitina/Yui/AuthenticationAgent")
    except GLib.Error as exc:
        print(f"Yui Polkit agent: {exc.message}", file=sys.stderr)
        return 0

    for signum in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, Gtk.main_quit)
    try:
        Gtk.main()
    finally:
        if agent.prompt is not None:
            agent.prompt.cancel()
        PolkitAgent.Listener.unregister(registration)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
