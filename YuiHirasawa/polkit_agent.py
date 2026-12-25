# SPDX-License-Identifier: GPL-3.0-or-later
"""GTK authentication agent for the current Yui login session."""

import locale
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


AGENT_PATH = "/org/libitina/Yui/AuthenticationAgent"
AGENT_INTERFACE = Gio.DBusNodeInfo.new_for_xml("""
<node>
  <interface name="org.freedesktop.PolicyKit1.AuthenticationAgent">
    <method name="BeginAuthentication">
      <arg type="s" direction="in"/>
      <arg type="s" direction="in"/>
      <arg type="s" direction="in"/>
      <arg type="a{ss}" direction="in"/>
      <arg type="s" direction="in"/>
      <arg type="a(sa{sv})" direction="in"/>
    </method>
    <method name="CancelAuthentication">
      <arg type="s" direction="in"/>
    </method>
  </interface>
</node>
""").interfaces[0]
ERROR_PREFIX = "org.freedesktop.PolicyKit1.Error."


def username(identity):
    uid = identity.get_uid()
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


class AuthenticationPrompt:
    def __init__(self, agent, invocation, message, identities, cookie):
        self.agent = agent
        self.invocation = invocation
        self.identities = identities
        self.cookie = cookie
        self.session = None
        self.finished = False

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
        self.dialog.show_all()
        self.start_session()
        if not self.finished:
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
        self.finish(cancelled=True)

    def finish(self, cancelled=False):
        if self.finished:
            return
        self.finished = True
        self.stop_session()
        self.entry.set_text("")
        self.dialog.destroy()
        self.agent.prompt = None
        if cancelled:
            self.invocation.return_dbus_error(ERROR_PREFIX + "Cancelled", "Authentication cancelled")
        else:
            self.invocation.return_value(None)


class Agent:
    def __init__(self, authority):
        self.authority = authority
        self.owner = authority.get_owner()
        self.prompt = None

    def handle_call(self, _bus, sender, _path, _interface, method, parameters, invocation):
        if sender != self.owner or sender != self.authority.get_owner():
            invocation.return_dbus_error("org.freedesktop.DBus.Error.AccessDenied",
                                         "Only the Polkit authority may request authentication")
            return

        if method == "CancelAuthentication":
            (cookie,) = parameters.unpack()
            if self.prompt is not None and self.prompt.cookie == cookie:
                self.prompt.cancel()
            invocation.return_value(None)
            return

        if self.prompt is not None:
            invocation.return_dbus_error(ERROR_PREFIX + "Failed", "Another authentication request is active")
            return

        _action, message, _icon, _details, cookie, identities = parameters.unpack()
        users = [Polkit.UnixUser.new(details["uid"]) for kind, details in identities
                 if kind == "unix-user"]
        if not users:
            invocation.return_dbus_error(ERROR_PREFIX + "NotSupported", "No user accounts to authenticate")
            return

        self.prompt = AuthenticationPrompt(self, invocation, message, users, cookie)
        self.prompt.start()


def main():
    if not Gtk.init_check()[0]:
        print("Yui Polkit agent: no GTK display", file=sys.stderr)
        return 0
    registration = 0
    try:
        subject = Polkit.UnixSession.new_for_process_sync(os.getpid(), None)
        authority = Polkit.Authority.get_sync(None)
        agent = Agent(authority)
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        # Reply over D-Bus directly. PyGObject drops the native callback data
        # passed to PolkitAgent.Listener's authentication virtual method.
        registration = bus.register_object(AGENT_PATH, AGENT_INTERFACE, agent.handle_call, None, None)
        authority.register_authentication_agent_sync(
            subject, locale.setlocale(locale.LC_MESSAGES), AGENT_PATH, None)
    except GLib.Error as exc:
        if registration:
            bus.unregister_object(registration)
        print(f"Yui Polkit agent: {exc.message}", file=sys.stderr)
        return 0

    def owner_changed(*_args):
        if authority.get_owner() != agent.owner:
            Gtk.main_quit()

    authority.connect("notify::owner", owner_changed)
    for signum in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, Gtk.main_quit)
    try:
        if authority.get_owner() == agent.owner:
            Gtk.main()
    finally:
        if agent.prompt is not None:
            agent.prompt.cancel()
        try:
            if authority.get_owner() == agent.owner:
                authority.unregister_authentication_agent_sync(subject, AGENT_PATH, None)
        except GLib.Error as exc:
            print(f"Yui Polkit agent: {exc.message}", file=sys.stderr)
        finally:
            bus.unregister_object(registration)
    return int(authority.get_owner() != agent.owner)


if __name__ == "__main__":
    raise SystemExit(main())
