"""Export Resonance's playback controls on the MPRIS session bus."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

from gi.repository import Gio, GLib

BUS_NAME = "org.mpris.MediaPlayer2.Resonance"
OBJECT_PATH = "/org/mpris/MediaPlayer2"
ROOT = "org.mpris.MediaPlayer2"
PLAYER = ROOT + ".Player"
NO_TRACK = OBJECT_PATH + "/TrackList/NoTrack"
LOOP_STATES = ("None", "Playlist", "Track")

INTERFACES = Gio.DBusNodeInfo.new_for_xml("""
<node>
  <interface name="org.mpris.MediaPlayer2">
    <method name="Raise"/>
    <method name="Quit"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="Fullscreen" type="b" access="readwrite"/>
    <property name="CanSetFullscreen" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
    <property name="HasTrackList" type="b" access="read"/>
    <property name="Identity" type="s" access="read"/>
    <property name="DesktopEntry" type="s" access="read"/>
    <property name="SupportedUriSchemes" type="as" access="read"/>
    <property name="SupportedMimeTypes" type="as" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/>
    <method name="Previous"/>
    <method name="Pause"/>
    <method name="PlayPause"/>
    <method name="Stop"/>
    <method name="Play"/>
    <method name="Seek"><arg type="x" direction="in"/></method>
    <method name="SetPosition"><arg type="o" direction="in"/><arg type="x" direction="in"/></method>
    <method name="OpenUri"><arg type="s" direction="in"/></method>
    <signal name="Seeked"><arg type="x"/></signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="readwrite"/>
    <property name="Rate" type="d" access="readwrite"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read">
      <annotation name="org.freedesktop.DBus.Property.EmitsChangedSignal" value="false"/>
    </property>
    <property name="MinimumRate" type="d" access="read"/>
    <property name="MaximumRate" type="d" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
  </interface>
</node>
""")


class Mpris:
    def __init__(self, window, connection):
        self.window = window
        self.connection = connection
        self.art_directory = None
        self.art_path = None
        self.art_generation = None
        mime_line = next((line for line in Path(__file__).with_name("app.desktop").read_text().splitlines()
                          if line.startswith("MimeType=")), "")
        self.mime_types = [mime for mime in mime_line.partition("=")[2].split(";") if mime]
        self.registrations = []
        try:
            for interface in INTERFACES.interfaces:
                self.registrations.append(connection.register_object(
                    OBJECT_PATH, interface, self.call, self.get, self.set))
        except GLib.Error:
            for registration in self.registrations:
                connection.unregister_object(registration)
            raise
        self.owner = Gio.bus_own_name_on_connection(connection, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE)
        self.previous = {ROOT: self.root_properties(), PLAYER: self.player_properties()}
        self.timer = GLib.timeout_add(250, self.publish)

    def close(self):
        GLib.source_remove(self.timer)
        Gio.bus_unown_name(self.owner)
        for registration in self.registrations:
            self.connection.unregister_object(registration)
        if self.art_directory:
            self.art_directory.cleanup()

    def root_properties(self):
        return {
            "CanQuit": GLib.Variant("b", True),
            "Fullscreen": GLib.Variant("b", self.window.tv_mode or self.window.is_fullscreen),
            "CanSetFullscreen": GLib.Variant("b", not self.window.tv_mode),
            "CanRaise": GLib.Variant("b", True),
            "HasTrackList": GLib.Variant("b", False),
            "Identity": GLib.Variant("s", "Resonance"),
            "DesktopEntry": GLib.Variant("s", "libitina-Resonance"),
            "SupportedUriSchemes": GLib.Variant("as", ["file"]),
            "SupportedMimeTypes": GLib.Variant("as", self.mime_types),
        }

    def track_id(self):
        return f"/org/libitina/Resonance/Track/{self.window.generation}" if self.window.current else NO_TRACK

    def update_artwork(self):
        window = self.window
        if self.art_generation != window.generation or not window.current:
            if self.art_path:
                self.art_path.unlink(missing_ok=True)
            self.art_path = None
            self.art_generation = None
        if window.current and window.art_found and self.art_generation is None:
            self.art_generation = window.generation
            try:
                if not self.art_directory:
                    self.art_directory = TemporaryDirectory(prefix="resonance-mpris-")
                path = Path(self.art_directory.name) / f"{window.generation}.png"
                if window.big_art.get_pixbuf().savev(str(path), "png", [], []):
                    self.art_path = path
            except (OSError, GLib.Error):
                pass

    def metadata(self):
        track = self.window.current
        self.update_artwork()
        if not track:
            return {}
        result = {
            "mpris:trackid": GLib.Variant("o", self.track_id()),
            "xesam:url": GLib.Variant("s", Path(track["path"]).as_uri()),
            "xesam:title": GLib.Variant("s", track["title"]),
            "xesam:artist": GLib.Variant("as", [track["artist"]]),
            "xesam:album": GLib.Variant("s", track["album"]),
        }
        if self.window.duration > 0:
            result["mpris:length"] = GLib.Variant("x", round(self.window.duration * GLib.USEC_PER_SEC))
        if self.art_path:
            result["mpris:artUrl"] = GLib.Variant("s", self.art_path.as_uri())
        return result

    def player_properties(self):
        window = self.window
        shuffled = window.shuffle_btn.get_active()
        can_play = bool(window.current or window.queue or len(window.store)
                        or (window.page == "Now playing" and window.visible_tracks()))
        can_seek = window.seek.is_sensitive()
        if shuffled and len(window.queue) > 1:
            can_next = len(window.shuffle_seen) < len(window.queue) or window.repeat == 1
        else:
            can_next = bool(window.queue and (window.index + 1 < len(window.queue) or window.repeat == 1))
        return {
            "PlaybackStatus": GLib.Variant("s", window.playback_status()),
            "LoopStatus": GLib.Variant("s", LOOP_STATES[window.repeat]),
            "Rate": GLib.Variant("d", 1.0),
            "Shuffle": GLib.Variant("b", shuffled),
            "Metadata": GLib.Variant("a{sv}", self.metadata()),
            "Volume": GLib.Variant("d", window.volume.get_value()),
            "MinimumRate": GLib.Variant("d", 1.0),
            "MaximumRate": GLib.Variant("d", 1.0),
            "CanGoNext": GLib.Variant("b", can_next),
            "CanGoPrevious": GLib.Variant("b", bool(window.index > 0 or window.shuffle_history or can_seek)),
            "CanPlay": GLib.Variant("b", can_play),
            "CanPause": GLib.Variant("b", can_play),
            "CanSeek": GLib.Variant("b", can_seek),
            "CanControl": GLib.Variant("b", True),
        }

    def publish(self):
        if self.connection.is_closed():
            return GLib.SOURCE_CONTINUE
        for interface, values in ((ROOT, self.root_properties()), (PLAYER, self.player_properties())):
            changed = {name: value for name, value in values.items()
                       if value != self.previous[interface][name]}
            if changed:
                self.connection.emit_signal(None, OBJECT_PATH, "org.freedesktop.DBus.Properties",
                                            "PropertiesChanged", GLib.Variant("(sa{sv}as)", (interface, changed, [])))
                self.previous[interface] = values
        return GLib.SOURCE_CONTINUE

    def seeked(self, seconds):
        if not self.connection.is_closed():
            self.connection.emit_signal(None, OBJECT_PATH, PLAYER, "Seeked",
                                        GLib.Variant("(x)", (round(seconds * GLib.USEC_PER_SEC),)))

    def get(self, _connection, _sender, _path, interface, name):
        if interface == ROOT:
            return self.root_properties()[name]
        if name == "Position":
            return GLib.Variant("x", round(self.window.position_seconds() * GLib.USEC_PER_SEC))
        return self.player_properties()[name]

    def set(self, _connection, _sender, _path, interface, name, value):
        window = self.window
        value = value.unpack()
        if interface == ROOT and name == "Fullscreen":
            if window.tv_mode:
                return value
            if value != window.is_fullscreen:
                window.toggle_fullscreen()
        elif name == "LoopStatus" and value in LOOP_STATES:
            window.set_repeat(LOOP_STATES.index(value))
        elif name == "Shuffle":
            window.shuffle_btn.set_active(value)
        elif name == "Volume" and math.isfinite(value):
            window.volume.set_value(max(0, min(value, 1)))
        elif name == "Rate" and value == 0:
            if window.playback_status() == "Playing":
                window.toggle_play(user_initiated=False)
        elif name != "Rate" or value != 1.0:
            return False
        self.publish()
        return True

    def call(self, _connection, _sender, _path, interface, method, parameters, invocation):
        window = self.window
        if interface == ROOT:
            if method == "Raise":
                window.present()
            elif method == "Quit":
                window.close()
            invocation.return_value(None)
            return

        values = self.player_properties()
        status = values["PlaybackStatus"].get_string()
        if method == "Next":
            if values["CanGoNext"].get_boolean():
                window.next_track(user_initiated=False, playback=status)
        elif method == "Previous":
            if values["CanGoPrevious"].get_boolean():
                window.previous(user_initiated=False, playback=status)
        elif method == "Stop":
            if status != "Stopped":
                window.stop()
        elif method in ("Play", "Pause", "PlayPause"):
            pause = method == "Pause" or (method == "PlayPause" and status == "Playing")
            if (pause and status == "Playing") or (
                    not pause and status != "Playing" and values["CanPlay"].get_boolean()):
                window.toggle_play(user_initiated=False)
        elif method == "OpenUri":
            uri, = parameters.unpack()
            file = Gio.File.new_for_uri(uri)
            path = file.get_path() if file.has_uri_scheme("file") else None
            if not path or not Path(path).is_file():
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs",
                                             "Resonance can open existing local files.")
                return
            window.open_paths([path], user_initiated=False)
        elif method in ("Seek", "SetPosition") and values["CanSeek"].get_boolean():
            if method == "Seek":
                offset, = parameters.unpack()
                target = max(0, window.position_seconds() + offset / GLib.USEC_PER_SEC)
                if target <= window.duration:
                    window.do_seek(target, accurate=True)
                elif values["CanGoNext"].get_boolean():
                    window.next_track(user_initiated=False, playback=status)
                else:
                    window.stop()
            else:
                track, position = parameters.unpack()
                target = position / GLib.USEC_PER_SEC
                if track == self.track_id() and 0 <= target <= window.duration:
                    window.do_seek(target, accurate=True)
        invocation.return_value(None)
        self.publish()
