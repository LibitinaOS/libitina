#!/usr/bin/env python3
"""Resonance — a local GTK 3 music and video player."""
import json
import os
import random
import sys
import threading
from pathlib import Path

import gi
for namespace, version in (
    ("Gtk", "3.0"), ("Gdk", "3.0"), ("Handy", "1"),
    ("Gst", "1.0"), ("GstPbutils", "1.0"),
):
    gi.require_version(namespace, version)
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gst, GstPbutils, Gtk, Handy, Pango

# The installer places the shared module alongside this file.
if not Path(__file__).with_name("cookiezi_cast.py").is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "Cookiezi"))
from cookiezi_cast import CastSession, cast_icon, pick_device

APP_ID = "org.libitina.Resonance"
CONFIG = Path(GLib.get_user_config_dir()) / "resonance"
CACHE = Path(GLib.get_user_cache_dir()) / "resonance"
AUDIO = {".mp3", ".flac", ".wav", ".ogg", ".oga", ".opus", ".m4a", ".aac",
         ".wma", ".aiff", ".aif", ".alac", ".ape", ".mka", ".mod", ".it",
         ".xm", ".s3m", ".mid", ".midi", ".ac3"}
VIDEO = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".wmv", ".m4v", ".mpeg",
         ".mpg", ".ts", ".m2ts", ".ogv", ".3gp", ".flv", ".vob"}
SUPPORTED = AUDIO | VIDEO

CSS = """
@define-color resonance_accent @theme_selected_bg_color;
@define-color resonance_accent_fg @theme_selected_fg_color;
@define-color resonance_surface mix(@theme_bg_color, @theme_fg_color, 0.04);
@define-color resonance_border mix(@theme_bg_color, @theme_fg_color, 0.14);

.resonance {
    background-color: @theme_bg_color;
    color: @theme_fg_color;
}

.res-header {
    background: @theme_bg_color;
    border-bottom: 1px solid @resonance_border;
    padding: 7px;
}

.sidebar {
    background: shade(@theme_bg_color, 0.94);
    padding: 13px 9px;
    border-right: 1px solid @resonance_border;
}

.sidebar row {
    border-radius: 9px;
    margin: 2px 0;
    padding: 10px 12px;
}

.sidebar row:selected {
    background: alpha(@resonance_accent, 0.20);
    color: @theme_fg_color;
}

.sidebar row:hover {
    background: alpha(@theme_fg_color, 0.07);
}

.sidebar row:selected:hover {
    background: alpha(@resonance_accent, 0.30);
}

.subtitle {
    color: mix(@theme_fg_color, @theme_bg_color, 0.28);
}

.library-header {
    padding: 16px 16px 12px;
}

.transport {
    background-color: shade(@theme_bg_color, 0.95);
    border-top: 1px solid @resonance_border;
    padding: 11px 17px;
}

.transport.fullscreen-overlay {
    background-color: alpha(shade(@theme_bg_color, 0.95), 0.93);
}

.compact .res-header {
    padding: 4px;
}

.compact .res-header button {
    min-width: 20px;
    padding-left: 5px;
    padding-right: 5px;
}

.compact .library-header {
    padding: 12px;
}

.compact .transport {
    padding-top: 7px;
    padding-bottom: 7px;
}

.compact .transport .secondary button {
    padding: 6px;
}

.transport button {
    border-radius: 99px;
    padding: 9px;
}

.transport .play {
    background: @resonance_accent;
    color: @resonance_accent_fg;
    border: none;
    min-width: 33px;
    min-height: 33px;
}

.transport .play:hover {
    background: shade(@resonance_accent, 1.15);
}

.transport .play:active {
    background: shade(@resonance_accent, 0.85);
}

.transport button:checked {
    color: @resonance_accent;
}

scale highlight {
    background-color: @resonance_accent;
}

.art {
    background: mix(@theme_bg_color, @resonance_accent, 0.12);
    border-radius: 18px;
    color: @resonance_accent;
}

.now-title {
    font-size: 24px;
    font-weight: 700;
}

.video-stage {
    background-color: #000000;
}

.small-art {
    background-color: mix(@theme_bg_color, @resonance_accent, 0.12);
    border-radius: 8px;
    color: @resonance_accent;
}
"""


def read_json(path, default):
    try:
        with path.open(encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)
    temporary.replace(path)


def fmt(seconds):
    seconds = max(0, int(seconds or 0))
    h, remainder = divmod(seconds, 3600)
    m, s = divmod(remainder, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def default_folders():
    result = []
    for kind, fallback in ((GLib.UserDirectory.DIRECTORY_MUSIC, "Music"),
                           (GLib.UserDirectory.DIRECTORY_VIDEOS, "Videos")):
        path = GLib.get_user_special_dir(kind) or str(Path.home() / fallback)
        if path not in result:
            result.append(path)
    return result


def bare_track(path):
    p = Path(path)
    return {"path": str(p), "title": p.stem, "artist": "Unknown artist",
            "album": "Unknown album", "duration": 0, "video": p.suffix.lower() in VIDEO}


def tag_string(tags, key):
    if tags:
        try:
            ok, value = tags.get_string(key)
            if ok and value:
                return value
        except (TypeError, GLib.Error):
            pass
    return None


def discover(path, discoverer):
    track = bare_track(path)
    try:
        info = discoverer.discover_uri(Path(path).as_uri())
        tags = [info.get_tags()]
        tags.extend(s.get_tags() for s in info.get_stream_list())
        for field, key in (("title", Gst.TAG_TITLE), ("artist", Gst.TAG_ARTIST),
                           ("album", Gst.TAG_ALBUM)):
            for t in tags:
                value = tag_string(t, key)
                if value:
                    track[field] = value
                    break
        duration = info.get_duration()
        if duration != Gst.CLOCK_TIME_NONE:
            track["duration"] = duration / Gst.SECOND
        streams = info.get_video_streams()
        if streams or info.get_audio_streams():
            track["video"] = any(not s.is_image() for s in streams)
    except (GLib.Error, OSError, TypeError):
        pass
    return track


def style(widget, name):
    widget.get_style_context().add_class(name)
    return widget


def label(text="", cls=None, xalign=0):
    widget = Gtk.Label(label=text, xalign=xalign)
    if cls:
        style(widget, cls)
    return widget


def icon(name, size=Gtk.IconSize.BUTTON):
    return Gtk.Image.new_from_icon_name(name, size)


def button(name, tooltip, callback, toggle=False):
    b = Gtk.ToggleButton() if toggle else Gtk.Button()
    b.set_image(icon(name))
    b.set_tooltip_text(tooltip)
    b.get_accessible().set_name(tooltip)
    b.set_relief(Gtk.ReliefStyle.NONE)
    b.connect("toggled" if toggle else "clicked", callback)
    return b


def pack(box, widget, expand=False, end=False):
    if end:
        box.pack_end(widget, expand, expand, 0)
    else:
        box.pack_start(widget, expand, expand, 0)
    return widget


def vbox(spacing=0):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def hbox(spacing=0):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)


def fit_art(width, height, limit):
    scale = min(1, limit / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


class PlayerWindow(Handy.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)
        self.set_title("Resonance")
        display = self.get_display()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        workarea = monitor.get_workarea() if monitor else None
        self.set_default_size(min(1100, workarea.width) if workarea else 1100,
                              min(740, workarea.height) if workarea else 740)
        self.set_icon_name("multimedia-player")
        style(self, "resonance")
        self.settings = read_json(CONFIG / "settings.json", {})
        self.folders = self.settings.get("folders", default_folders())
        if not isinstance(self.folders, list):
            self.folders = default_folders()
        self.extra_files = set(self.settings.get("files", []))
        self.library = {}
        self.cache = read_json(CACHE / "library.json", {})
        self.library = {p: entry["track"] for p, entry in self.cache.items()
                        if isinstance(entry, dict) and "track" in entry and Path(p).is_file()}
        self.queue = []
        self.index = -1
        self.current = None
        self.page = "Songs"
        self.group = None
        self.scanning = False
        self.rescan_pending = False
        self.closing = False
        self.want_play = False
        self.dragging = False
        self.updating = False
        self.is_fullscreen = False
        self.controls_timeout = 0
        self.controls_hovered = False
        self.sidebar_wanted = True
        self.compact = False
        self.repeat = 0
        self.shuffle_history = []
        self.shuffle_seen = set()
        self.duration = 0
        self.art_found = False
        self.generation = 0
        self.error_dialog = None
        self.cast_session = None
        self.cast_stopping = False
        self.cast_ready = False
        self.cast_upload = None
        self.cast_volume = None
        self.cast_polling = False
        self.cast_poll_at = 0

        self.player = Gst.ElementFactory.make("playbin", "player")
        self.sink = Gst.ElementFactory.make("gtksink", "embedded-video")
        if not self.player or not self.sink:
            raise RuntimeError("GStreamer playbin or gtksink is missing. Install the GTK and base GStreamer plugins.")
        self.player.set_property("video-sink", self.sink)
        self.player.set_property("volume", min(1, max(0, float(self.settings.get("volume", .8)))))
        self.bus = self.player.get_bus()
        self.bus.add_signal_watch()
        self.bus.connect("message", self.on_message)
        self.player.connect("notify::n-video", self.video_changed)

        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme",
                                              bool(self.settings.get("dark", True)))
        self.build()
        self.main_overlay.show_all()
        if workarea and workarea.width < 650:
            self.set_compact_layout(True)
        self.connect("key-press-event", self.on_key)
        self.connect("delete-event", self.on_delete)
        self.connect("window-state-event", self.on_window_state)
        self.timer = GLib.timeout_add(250, self.tick)
        self.show()
        self.navigate("Songs")
        self.scan()

    def save_settings(self):
        self.settings.update(folders=self.folders, files=sorted(self.extra_files),
                             volume=self.player.get_property("volume"))
        try:
            write_json(CONFIG / "settings.json", self.settings)
        except OSError:
            pass

    def build(self):
        root = self.root = vbox()
        self.main_overlay = Gtk.Overlay()
        self.add(self.main_overlay)
        self.main_overlay.add(root)
        self.header = style(Handy.HeaderBar(), "res-header")
        self.header_spacing = self.header.get_property("spacing")
        self.header.set_title("Resonance")
        self.header.set_show_close_button(True)
        self.compact_titlebar = vbox()
        self.compact_titlebar.set_valign(Gtk.Align.CENTER)
        self.compact_title = label("", "title", .5)
        self.compact_title.set_ellipsize(Pango.EllipsizeMode.END)
        pack(self.compact_titlebar, self.compact_title)
        self.compact_subtitle = label("", "subtitle", .5)
        self.compact_subtitle.set_ellipsize(Pango.EllipsizeMode.END)
        self.compact_subtitle.set_no_show_all(True)
        pack(self.compact_titlebar, self.compact_subtitle)
        self.header.connect("notify::subtitle", self.update_compact_subtitle)
        self.compact_titlebar.show_all()
        self.navigation_button = button("open-menu-symbolic", "Toggle navigation", self.toggle_sidebar)
        self.header.pack_start(self.navigation_button)
        self.open_button = button("document-open-symbolic", "Open media files (Ctrl+O)", self.open_dialog)
        self.open_button.set_no_show_all(True)
        self.open_button.show()
        self.header.pack_start(self.open_button)
        menu = Gtk.MenuButton()
        menu.set_image(icon("emblem-system-symbolic"))
        menu.set_relief(Gtk.ReliefStyle.NONE)
        menu.set_tooltip_text("Settings")
        pop = Gtk.Popover.new(menu)
        items = vbox(8)
        items.set_border_width(12)
        self.open_menu_item = Gtk.Button(label="Open media files…")
        self.open_menu_item.set_relief(Gtk.ReliefStyle.NONE)
        self.open_menu_item.set_no_show_all(True)
        self.open_menu_item.connect("clicked", lambda b: (pop.popdown(), self.open_dialog(b)))
        pack(items, self.open_menu_item)
        for title, callback in (("Manage library folders", self.manage_folders),
                                ("Rescan library", lambda *_: self.scan()),
                                ("Switch light / dark appearance", self.toggle_theme),
                                ("About Resonance", self.about)):
            item = Gtk.Button(label=title)
            item.set_relief(Gtk.ReliefStyle.NONE)
            item.connect("clicked", lambda b, cb=callback: (pop.popdown(), cb(b)))
            pack(items, item)
        pop.add(items)
        items.show_all()
        menu.set_popover(pop)
        self.header.pack_end(menu)
        pack(root, self.header)

        self.body_wide = hbox()
        self.body_compact = Handy.Deck()
        self.body_compact.set_transition_type(Handy.DeckTransitionType.SLIDE)
        self.body_compact.set_homogeneous(Gtk.Orientation.VERTICAL, False)
        self.body_compact.set_can_swipe_back(True)
        self.body_compact.set_can_swipe_forward(True)
        self.body_layout = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        self.body_layout.add(self.body_wide)
        self.body_layout.add(self.body_compact)
        self.body = self.body_wide
        pack(root, self.body_layout, True)
        self.sidebar = style(vbox(12), "sidebar")
        self.sidebar.set_size_request(190, -1)
        self.sidebar_panel = Gtk.ScrolledWindow()
        self.sidebar_panel.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.sidebar_panel.add(self.sidebar)
        self.sidebar_pane = vbox()
        self.sidebar_header = style(Handy.HeaderBar(title="Library"), "res-header")
        self.sidebar_header.set_show_close_button(True)
        self.sidebar_header.set_no_show_all(True)
        pack(self.sidebar_pane, self.sidebar_header)
        pack(self.sidebar_pane, self.sidebar_panel, True)
        pack(self.body_wide, self.sidebar_pane)
        self.nav = Gtk.ListBox()
        self.nav.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.nav.set_activate_on_single_click(True)
        self.nav.get_style_context().add_class("navigation-sidebar")
        pack(self.sidebar, self.nav)
        self.nav_rows = {}
        for name, symbol in (("Songs", "audio-x-generic-symbolic"),
                             ("Albums", "media-optical-symbolic"),
                             ("Artists", "avatar-default-symbolic"),
                             ("Videos", "video-x-generic-symbolic"),
                             ("Now playing", "media-playback-start-symbolic"),
                             ("Play queue", "view-list-symbolic")):
            row = Gtk.ListBoxRow()
            contents = hbox(10)
            pack(contents, icon(symbol))
            pack(contents, label(name), True)
            row.add(contents)
            self.nav.add(row)
            self.nav_rows[name] = row
        self.nav.connect("row-activated", self.on_nav)
        self.scan_label = label("Scanning library…", "subtitle")
        self.scan_label.set_no_show_all(True)
        self.scan_label.set_line_wrap(True)
        self.scan_label.set_margin_start(10)
        pack(self.sidebar, self.scan_label, end=True)
        self.sidebar_folders = Gtk.Button(label="Library folders…")
        self.sidebar_folders.set_no_show_all(True)
        self.sidebar_folders.set_relief(Gtk.ReliefStyle.NONE)
        self.sidebar_folders.connect("clicked", self.manage_folders)
        pack(self.sidebar, self.sidebar_folders, end=True)

        self.stack = Gtk.Stack()
        self.stack.set_hexpand(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(140)
        self.content_pane = vbox()
        self.content_pane.set_hexpand(True)
        pack(self.content_pane, self.stack, True)
        pack(self.body_wide, self.content_pane, True)
        self.build_library()
        self.build_now()
        self.transport = self.build_transport()
        pack(root, self.transport)
        self.controls_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.CROSSFADE,
            transition_duration=200,
        )
        self.controls_overlay = Gtk.EventBox(visible_window=False, valign=Gtk.Align.END)
        self.controls_overlay.add(self.controls_revealer)
        self.controls_overlay.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.controls_overlay.connect("enter-notify-event", self.on_controls_crossing, True)
        self.controls_overlay.connect("leave-notify-event", self.on_controls_crossing, False)
        self.main_overlay.add_overlay(self.controls_overlay)
        self.main_overlay.set_overlay_pass_through(self.controls_overlay, True)
        self.now_stack.connect("notify::visible-child-name", self.update_fullscreen_controls)

    def build_library(self):
        page = vbox()
        header = style(hbox(9), "library-header")
        self.group_back = button("go-previous-symbolic", "Back to groups", self.back_group)
        pack(header, self.group_back)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search your library")
        self.search.set_width_chars(18)
        self.search.connect("search-changed", self.on_search_changed)
        self.search.show()
        self.search_button = Gtk.MenuButton(relief=Gtk.ReliefStyle.NONE)
        self.search_button.set_image(icon("system-search-symbolic"))
        self.search_button.set_tooltip_text("Search your library")
        self.search_button.get_accessible().set_name("Search your library")
        self.search_button.set_no_show_all(True)
        self.search_popover = Gtk.Popover.new(self.search_button)
        self.search_popover.set_border_width(8)
        self.search_popover.add(self.search)
        self.search_popover.connect("map", self.focus_search)
        self.search_button.set_popover(self.search_popover)
        self.header.pack_start(self.search_button)
        self.count = label("", "subtitle")
        pack(header, self.count, True)
        self.play_all = Gtk.Button(label="Play all")
        self.play_all.set_image(icon("media-playback-start-symbolic"))
        self.play_all.set_always_show_image(True)
        style(self.play_all, "suggested-action")
        self.play_all.connect("clicked", self.play_visible)
        pack(header, self.play_all)
        self.add_queue_btn = button("list-add-symbolic", "Add selected tracks to queue", self.add_selected)
        pack(header, self.add_queue_btn)
        self.remove_queue_btn = button("list-remove-symbolic", "Remove selected entries from queue", self.remove_selected)
        pack(header, self.remove_queue_btn)
        pack(page, header)
        self.store = Gtk.ListStore(str, str, str, str, str, str, int)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.set_enable_search(False)
        self.tree.set_headers_visible(True)
        self.tree.set_rules_hint(True)
        self.tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.tree.connect("row-activated", self.row_activated)
        self.columns = []
        for i, name in enumerate(("Title", "Artist", "Album", "Length")):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            renderer.set_padding(12, 8)
            if i == 3:
                renderer.set_property("xalign", 1.0)
            column = Gtk.TreeViewColumn(name, renderer, text=i)
            column.set_resizable(True)
            column.set_expand(i == 0)
            column.set_min_width(72 if i == 3 else 120)
            if i == 3:
                column.set_alignment(1)
            self.tree.append_column(column)
            self.columns.append(column)
        self.list_stack = Gtk.Stack()
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        self.list_stack.add_named(scroll, "list")
        empty = vbox(12)
        empty.set_valign(Gtk.Align.CENTER)
        empty.set_halign(Gtk.Align.CENTER)
        empty_icon = icon("folder-music-symbolic")
        empty_icon.set_pixel_size(64)
        pack(empty, empty_icon)
        self.empty_title = label("Nothing here yet", "now-title", .5)
        pack(empty, self.empty_title)
        self.empty_text = label("Add a folder to discover your media.", "subtitle", .5)
        self.empty_text.set_line_wrap(True)
        self.empty_text.set_justify(Gtk.Justification.CENTER)
        pack(empty, self.empty_text)
        add_folder = Gtk.Button(label="Manage library folders")
        add_folder.connect("clicked", self.manage_folders)
        pack(empty, add_folder)
        empty_scroll = Gtk.ScrolledWindow()
        empty_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        empty_scroll.add(empty)
        self.list_stack.add_named(empty_scroll, "empty")
        pack(page, self.list_stack, True)
        self.stack.add_named(page, "library")

    def build_now(self):
        self.now_stack = Gtk.Stack()
        music = vbox(16)
        music.set_margin_top(18)
        music.set_margin_bottom(18)
        music.set_margin_start(10)
        music.set_margin_end(10)
        music.set_valign(Gtk.Align.CENTER)
        music.set_halign(Gtk.Align.CENTER)
        self.art_frame = style(Gtk.EventBox(), "art")
        self.art_frame.set_size_request(250, 250)
        self.art_frame.set_halign(Gtk.Align.CENTER)
        self.big_art = icon("audio-x-generic-symbolic")
        self.big_art.set_pixel_size(110)
        self.art_frame.add(self.big_art)
        pack(music, self.art_frame)
        self.now_title = label("Nothing playing", "now-title", .5)
        self.now_title.set_line_wrap(True)
        self.now_title.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.now_title.set_justify(Gtk.Justification.CENTER)
        self.now_title.set_max_width_chars(52)
        pack(music, self.now_title)
        self.now_artist = label("Choose a song or video to begin", "subtitle", .5)
        self.now_artist.set_line_wrap(True)
        self.now_artist.set_justify(Gtk.Justification.CENTER)
        self.now_artist.set_max_width_chars(45)
        pack(music, self.now_artist)
        clamp = Handy.Clamp()
        clamp.set_maximum_size(760)
        clamp.add(music)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(clamp)
        self.now_stack.add_named(scroll, "music")
        stage = style(Gtk.EventBox(), "video-stage")
        video = self.sink.get_property("widget")
        video.set_hexpand(True)
        video.set_vexpand(True)
        stage.add(video)
        stage.set_above_child(True)
        stage.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
        stage.connect("button-press-event", self.video_click)
        stage.connect("motion-notify-event", self.video_motion)
        self.now_stack.add_named(stage, "video")
        self.stack.add_named(self.now_stack, "now")

    def build_transport(self):
        outer = style(vbox(8), "transport")
        seek_row = hbox(10)
        self.elapsed = label("0:00", "subtitle")
        self.elapsed.set_width_chars(5)
        pack(seek_row, self.elapsed)
        self.seek = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.seek.set_draw_value(False)
        self.seek.set_sensitive(False)
        self.seek.connect("button-press-event", self.seek_press)
        self.seek.connect("button-release-event", self.seek_release)
        self.seek.connect("value-changed", self.seek_changed)
        self.seek.get_accessible().set_name("Playback position")
        pack(seek_row, self.seek, True)
        self.total = label("0:00", "subtitle", 1)
        self.total.set_width_chars(5)
        pack(seek_row, self.total)
        pack(outer, seek_row)

        bar = self.transport_wide = hbox(12)
        bar.set_size_request(620, -1)
        info = self.transport_info = hbox(9)
        cover = style(Gtk.EventBox(), "small-art")
        cover.set_size_request(46, 46)
        self.small_art = icon("audio-x-generic-symbolic")
        self.small_art.set_pixel_size(27)
        cover.add(self.small_art)
        cover.connect("button-press-event", lambda *_: self.navigate("Now playing"))
        pack(info, cover)
        meta = vbox(3)
        meta.set_valign(Gtk.Align.CENTER)
        self.mini_title = label("Nothing playing")
        self.mini_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.mini_title.set_max_width_chars(24)
        self.mini_artist = label("Select media", "subtitle")
        self.mini_artist.set_ellipsize(Pango.EllipsizeMode.END)
        self.mini_artist.set_max_width_chars(24)
        pack(meta, self.mini_title)
        pack(meta, self.mini_artist)
        pack(info, meta, True)
        pack(bar, info, True)

        controls = self.transport_controls = hbox(3)
        self.shuffle_btn = button("media-playlist-shuffle-symbolic", "Shuffle queue", self.shuffle_changed, True)
        pack(controls, self.shuffle_btn)
        pack(controls, button("media-skip-backward-symbolic", "Previous track", self.previous))
        self.play_btn = style(button("media-playback-start-symbolic", "Play / pause (Space)", self.toggle_play), "play")
        pack(controls, self.play_btn)
        pack(controls, button("media-skip-forward-symbolic", "Next track", self.next_track))
        self.repeat_btn = button("media-playlist-repeat-symbolic", "Repeat: off", self.cycle_repeat)
        pack(controls, self.repeat_btn)
        bar.set_center_widget(controls)
        right = self.transport_actions = style(hbox(5), "secondary")
        self.volume = Gtk.VolumeButton()
        self.volume.set_value(self.player.get_property("volume"))
        self.volume.set_tooltip_text("Volume")
        self.volume.connect("value-changed", self.volume_changed)
        pack(right, self.volume)
        self.cast_btn = Gtk.Button(relief=Gtk.ReliefStyle.NONE)
        self.cast_btn.add(cast_icon(dark=bool(self.settings.get("dark", True))))
        self.cast_btn.connect("clicked", self.toggle_cast)
        self.update_cast_button()
        pack(right, self.cast_btn)
        pack(right, button("view-list-symbolic", "Show play queue", lambda *_: self.navigate("Play queue")))
        pack(right, button("view-fullscreen-symbolic", "Toggle fullscreen", self.toggle_fullscreen))
        pack(bar, right, end=True)
        self.transport_compact = vbox(5)
        self.transport_details = pack(self.transport_compact, hbox(6))
        self.transport_compact_controls = pack(self.transport_compact, hbox())
        self.transport_layout = Handy.Squeezer()
        self.transport_layout.set_homogeneous(False)
        self.transport_layout.add(bar)
        self.transport_layout.add(self.transport_compact)
        self.transport_layout.connect("notify::visible-child", self.on_transport_layout)
        pack(outer, self.transport_layout)
        return outer

    def on_transport_layout(self, *_):
        # Move the live controls after libhandy finishes allocating the layout.
        if not self.closing:
            GLib.idle_add(self.update_layout)

    def update_layout(self):
        if self.closing:
            return GLib.SOURCE_REMOVE
        compact = self.transport_layout.get_visible_child() == self.transport_compact
        if compact == self.compact:
            return GLib.SOURCE_REMOVE
        self.set_compact_layout(compact)
        return GLib.SOURCE_REMOVE

    def set_compact_layout(self, compact):
        self.compact = compact
        context = self.get_style_context()
        if compact:
            context.add_class("compact")
        else:
            context.remove_class("compact")
        self.sidebar_header.set_visible(compact)
        self.scan_label.set_visible(compact)
        self.sidebar_folders.set_visible(compact)
        self.open_button.set_visible(not compact)
        self.open_menu_item.set_visible(compact)
        self.header.set_custom_title(self.compact_titlebar if compact else None)
        self.header.set_property("spacing", 2 if compact else self.header_spacing)
        nav_label = "Back to library navigation" if compact else "Toggle navigation"
        self.navigation_button.set_image(icon("go-previous-symbolic" if compact else "open-menu-symbolic"))
        self.navigation_button.set_tooltip_text(nav_label)
        self.navigation_button.get_accessible().set_name(nav_label)
        self.header.get_parent().remove(self.header)
        header_parent = self.content_pane if compact else self.root
        pack(header_parent, self.header)
        header_parent.reorder_child(self.header, 0)
        self.stack.set_vhomogeneous(not compact)
        for widget in (self.sidebar_pane, self.content_pane):
            self.body.remove(widget)
        if compact:
            self.body = self.body_compact
            self.body.add(self.sidebar_pane)
            self.body.add(self.content_pane)
            self.body.set_visible_child(self.content_pane)
        else:
            self.body = self.body_wide
            pack(self.body, self.sidebar_pane)
            pack(self.body, self.content_pane, True)
        self.body_layout.set_visible_child(self.body)
        self.sidebar_pane.set_visible(not self.is_fullscreen and (compact or self.sidebar_wanted))

        details = self.transport_details if compact else self.transport_wide
        playback = self.transport_compact_controls if compact else self.transport_wide
        self.search_popover.popdown()
        for widget in (self.transport_info, self.transport_actions, self.transport_controls):
            widget.get_parent().remove(widget)
        pack(details, self.transport_info, True)
        pack(details, self.transport_actions, end=True)
        playback.set_center_widget(self.transport_controls)
        self.update_library_title()
        self.update_library_columns()

    def focus_search(self, *_):
        def focus_entry():
            if self.search_popover.get_mapped():
                self.search.grab_focus()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(focus_entry)

    def on_search_changed(self, *_):
        context = self.search_button.get_style_context()
        if self.search.get_text().strip():
            context.add_class("suggested-action")
        else:
            context.remove_class("suggested-action")
        self.refresh()

    def update_library_title(self):
        title = self.group or self.page
        self.header.set_title(title if self.compact or self.group else "Resonance")
        self.compact_title.set_text(title)
        self.search_button.set_visible(self.page != "Now playing")

    def update_compact_subtitle(self, *_):
        subtitle = self.header.get_subtitle() or ""
        self.compact_subtitle.set_text(subtitle)
        self.compact_subtitle.set_visible(bool(subtitle))

    def on_nav(self, _box, row):
        for name, r in self.nav_rows.items():
            if r == row:
                self.navigate(name)
                break

    def navigate(self, page):
        self.page = page
        self.group = None
        self.search_popover.popdown()
        self.search.set_text("")
        self.nav.select_row(self.nav_rows[page])
        if self.compact:
            self.body_compact.set_visible_child(self.content_pane)
        self.update_library_title()
        if page == "Now playing":
            self.stack.set_visible_child_name("now")
        else:
            if self.is_fullscreen:
                self.unfullscreen()
            self.stack.set_visible_child_name("library")
            self.refresh()
        self.update_fullscreen_controls()
        return True

    def back_group(self, *_):
        self.group = None
        self.search.set_text("")
        self.refresh()

    def visible_tracks(self):
        query = self.search.get_text().strip().casefold()
        if self.page == "Play queue":
            tracks = [self.library.get(path, bare_track(path)) for path in self.queue]
        else:
            tracks = [t for t in self.library.values() if t["video"] == (self.page == "Videos")]
            if self.group:
                field = "album" if self.page == "Albums" else "artist"
                tracks = [t for t in tracks if t[field] == self.group]
            tracks.sort(key=lambda t: (t["title"].casefold(), t["artist"].casefold(), t["path"]))
        return [t for t in tracks if not query or query in
                " ".join(t[k] for k in ("title", "artist", "album", "path")).casefold()]

    def refresh(self):
        if self.page == "Now playing":
            return
        grouped = self.page in ("Albums", "Artists") and not self.group
        self.group_back.set_visible(bool(self.group))
        self.update_library_title()
        self.remove_queue_btn.set_visible(self.page == "Play queue")
        self.add_queue_btn.set_visible(not grouped and self.page != "Play queue")
        tracks = self.visible_tracks()
        self.store.clear()
        if grouped:
            field = "album" if self.page == "Albums" else "artist"
            groups = {}
            for track in tracks:
                groups.setdefault(track[field], []).append(track)
            for name, members in sorted(groups.items(), key=lambda v: v[0].casefold()):
                artists = sorted({t["artist"] for t in members})
                desc = artists[0] if field == "album" and len(artists) == 1 else ""
                self.store.append([name, desc, f"{len(members)} tracks",
                                   fmt(sum(t["duration"] for t in members)), "", name, -1])
            self.columns[0].set_title("Album" if field == "album" else "Artist")
            self.columns[1].set_title("Artist")
            self.columns[2].set_title("Tracks")
            self.count.set_text(f"{len(groups)} {'albums' if field == 'album' else 'artists'}")
        else:
            self.columns[0].set_title("Title")
            self.columns[1].set_title("Artist")
            self.columns[2].set_title("Album")
            queue_positions = list(enumerate(self.queue)) if self.page == "Play queue" else []
            query = self.search.get_text().strip().casefold()
            if queue_positions:
                rows = []
                for i, path in queue_positions:
                    t = self.library.get(path, bare_track(path))
                    if not query or query in " ".join(t[k] for k in ("title", "artist", "album", "path")).casefold():
                        rows.append((i, t))
            else:
                rows = [(-1, t) for t in tracks]
            for i, t in rows:
                prefix = "▶  " if (i == self.index and i >= 0) or (i < 0 and self.current and t["path"] == self.current["path"]) else ""
                self.store.append([prefix + t["title"], t["artist"], t["album"],
                                   fmt(t["duration"]) if t["duration"] else "—", t["path"], "", i])
            self.count.set_text(f"{len(tracks)} {'videos' if self.page == 'Videos' else 'tracks'}")
        has_rows = len(self.store) > 0
        self.update_library_columns()
        self.play_all.set_sensitive(bool(tracks))
        self.add_queue_btn.set_sensitive(has_rows)
        self.remove_queue_btn.set_sensitive(has_rows)
        self.empty_title.set_text("No matches" if self.search.get_text() else "Nothing here yet")
        self.empty_text.set_text("Try a different search." if self.search.get_text() else
                                 "Play some media to fill the queue." if self.page == "Play queue" else
                                 "Add a folder to discover your media.")
        self.list_stack.set_visible_child_name("list" if has_rows else "empty")

    def row_activated(self, _tree, path, _column):
        row = self.store[path]
        if row[5]:
            self.group = row[5]
            self.search.set_text("")
            self.refresh()
            return
        if self.page == "Play queue":
            self.play_index(row[6])
        else:
            self.set_queue([r[4] for r in self.store], path.get_indices()[0])

    def play_visible(self, *_):
        if self.page == "Play queue":
            if len(self.store):
                self.play_index(self.store[0][6])
        else:
            self.set_queue([t["path"] for t in self.visible_tracks()])

    def add_selected(self, *_):
        model, paths = self.tree.get_selection().get_selected_rows()
        self.queue.extend(model[p][4] for p in paths if model[p][4])
        self.scan_label.set_text(f"{len(self.queue)} tracks in play queue")

    def remove_selected(self, *_):
        model, rows = self.tree.get_selection().get_selected_rows()
        indexes = sorted({model[p][6] for p in rows if model[p][6] >= 0}, reverse=True)
        for i in indexes:
            self.queue.pop(i)
            if i < self.index:
                self.index -= 1
            elif i == self.index:
                self.stop()
                self.current = None
                self.index = -1
                self.reset_art()
                self.update_metadata()
                self.now_stack.set_visible_child_name("music")
                self.duration = 0
                self.elapsed.set_text("0:00")
                self.total.set_text("0:00")
                self.updating = True
                self.seek.set_value(0)
                self.updating = False
        self.shuffle_history.clear()
        self.shuffle_seen = {self.index} if self.index >= 0 else set()
        self.refresh()

    def set_queue(self, paths, start=0):
        self.queue = list(paths)
        self.shuffle_history.clear()
        self.shuffle_seen.clear()
        if self.queue:
            self.play_index(start)

    def play_index(self, index, *, reveal_video=True):
        if not 0 <= index < len(self.queue):
            return
        self.generation += 1
        self.player.set_state(Gst.State.NULL)
        self.index = index
        self.shuffle_seen.add(index)
        path = self.queue[index]
        self.current = dict(self.library.get(path, bare_track(path)))
        self.duration = self.current["duration"]
        self.art_found = False
        self.reset_art()
        self.update_metadata()
        self.now_stack.set_visible_child_name("video" if self.current["video"] and not self.cast_session else "music")
        if self.current["video"] and reveal_video:
            self.navigate("Now playing")
        self.player.set_property("uri", Path(path).as_uri())
        self.want_play = True
        if self.cast_session:
            self.cast_track(path)
        else:
            self.player.set_state(Gst.State.PLAYING)
        self.set_play_icon(True)
        self.updating = True
        self.seek.set_range(0, max(1, self.duration))
        self.seek.set_value(0)
        self.seek.set_sensitive(self.duration > 0 and not self.cast_session)
        self.updating = False
        self.elapsed.set_text("0:00")
        self.total.set_text(fmt(self.duration))
        self.refresh()

    def stop(self):
        self.want_play = False
        if self.cast_session:
            self.cast_ready = False
            self.generation += 1
            if self.cast_upload:
                self.cast_upload.cancel()
            self.send_cast(lambda device: device.stop())
        else:
            self.player.set_state(Gst.State.NULL)
        self.set_play_icon(False)
        self.seek.set_sensitive(False)

    def toggle_play(self, *_):
        if not self.current:
            if self.queue:
                self.play_index(0)
            else:
                self.play_visible()
            return
        if self.cast_session and not self.cast_ready:
            if self.cast_upload:
                self.want_play = not self.want_play
                self.set_play_icon(self.want_play)
            else:
                self.play_index(self.index)
            return
        self.want_play = not self.want_play
        if self.cast_session:
            paused = not self.want_play
            self.send_cast(lambda device: device.set_paused(paused))
        else:
            self.player.set_state(Gst.State.PLAYING if self.want_play else Gst.State.PAUSED)
        self.set_play_icon(self.want_play)

    def set_play_icon(self, playing):
        self.play_btn.set_image(icon("media-playback-pause-symbolic" if playing else "media-playback-start-symbolic"))
        self.reveal_video_controls()

    def next_track(self, *_ , automatic=False):
        if not self.queue:
            return
        if automatic and self.repeat == 2:
            self.play_index(self.index, reveal_video=False)
            return
        if self.shuffle_btn.get_active() and len(self.queue) > 1:
            remaining = [i for i in range(len(self.queue)) if i not in self.shuffle_seen]
            if not remaining and self.repeat == 1:
                self.shuffle_seen = {self.index}
                remaining = [i for i in range(len(self.queue)) if i != self.index]
            if remaining:
                self.shuffle_history.append(self.index)
                self.play_index(random.choice(remaining), reveal_video=not automatic)
            elif automatic:
                self.finish_queue()
        elif self.index + 1 < len(self.queue):
            self.play_index(self.index + 1, reveal_video=not automatic)
        elif self.repeat == 1:
            self.play_index(0, reveal_video=not automatic)
        elif automatic:
            self.finish_queue()

    def finish_queue(self):
        self.want_play = False
        if not self.cast_session:
            self.player.set_state(Gst.State.PAUSED)
            self.do_seek(0)
        self.set_play_icon(False)

    def previous(self, *_):
        if self.cast_session:
            position = self.seek.get_value() if self.cast_ready else 0
        else:
            ok, pos = self.player.query_position(Gst.Format.TIME)
            position = pos / Gst.SECOND if ok else 0
        if position > 3:
            self.do_seek(0)
        elif self.shuffle_btn.get_active() and self.shuffle_history:
            self.play_index(self.shuffle_history.pop())
        elif self.index > 0:
            self.play_index(self.index - 1)
        elif self.current:
            self.do_seek(0)

    def shuffle_changed(self, *_):
        self.shuffle_history.clear()
        self.shuffle_seen = {self.index} if self.index >= 0 else set()

    def cycle_repeat(self, *_):
        self.repeat = (self.repeat + 1) % 3
        self.repeat_btn.set_tooltip_text(("Repeat: off", "Repeat: queue", "Repeat: current track")[self.repeat])
        self.repeat_btn.set_image(icon("media-playlist-repeat-song-symbolic" if self.repeat == 2 else "media-playlist-repeat-symbolic"))
        context = self.repeat_btn.get_style_context()
        if self.repeat:
            context.add_class("suggested-action")
        else:
            context.remove_class("suggested-action")

    def volume_changed(self, _button, value):
        self.player.set_property("volume", value)
        if self.cast_session:
            if self.cast_volume:
                self.cast_volume.cancel()
            if self.cast_ready:
                self.cast_volume = self.send_cast(lambda device: device.set_volume(value))

    def seek_press(self, *_):
        self.dragging = True
        return False

    def seek_release(self, *_):
        self.dragging = False
        self.do_seek(self.seek.get_value())
        self.reveal_video_controls()
        return False

    def seek_changed(self, *_):
        if not self.updating:
            self.elapsed.set_text(fmt(self.seek.get_value()))
            if not self.dragging:
                self.do_seek(self.seek.get_value())

    def do_seek(self, seconds):
        if self.current and self.duration:
            seconds = max(0, min(seconds, self.duration))
            if self.cast_session:
                if self.cast_ready:
                    self.send_cast(lambda device: device.seek(seconds))
            else:
                self.player.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                                        int(seconds * Gst.SECOND))

    def tick(self):
        if self.closing:
            return False
        if self.cast_session:
            if self.cast_ready:
                self.poll_cast()
            return True
        if self.current:
            ok, duration = self.player.query_duration(Gst.Format.TIME)
            if ok and duration > 0:
                self.duration = duration / Gst.SECOND
                self.total.set_text(fmt(self.duration))
                self.seek.set_sensitive(True)
            ok, position = self.player.query_position(Gst.Format.TIME)
            if ok and not self.dragging:
                self.update_position(position / Gst.SECOND)
        return True

    def update_position(self, position):
        self.updating = True
        self.seek.set_range(0, max(1, self.duration))
        self.seek.set_value(position)
        self.elapsed.set_text(fmt(position))
        self.updating = False

    def update_cast_button(self):
        description = "Cast to Cookiezi"
        context = self.cast_btn.get_style_context()
        if self.cast_session:
            description = f"Stop casting to {self.cast_session.device.name}"
            context.add_class("suggested-action")
        else:
            context.remove_class("suggested-action")
        if self.cast_stopping:
            description = "Stopping Cookiezi playback…"
        self.cast_btn.set_tooltip_text(description)
        self.cast_btn.get_accessible().set_name(description)

    def toggle_cast(self, *_):
        if self.cast_stopping:
            return
        if self.cast_session:
            session = self.cast_session
            self.cast_stopping = bool(self.cast_upload or self.cast_ready)
            self.leave_cast()
            if not self.cast_stopping:
                session.close(cancel_pending=False)
                return

            def stopped(_result, error):
                session.close()
                if not self.closing:
                    self.cast_stopping = False
                    self.update_cast_button()
                    if error:
                        self.alert("Could not stop casting", str(error))

            session.submit(lambda device: device.stop(), stopped)
            return

        device = pick_device(self)
        if device and not self.closing:
            self.cast_session = CastSession(device)
            self.cast_polling = False
            self.header.set_subtitle(f"Connected to {device.name}")
            self.update_cast_button()
            if self.current:
                self.play_index(self.index)

    def leave_cast(self):
        self.cast_session = None
        self.cast_ready = False
        self.cast_polling = False
        for pending in (self.cast_upload, self.cast_volume):
            if pending:
                pending.cancel()
        self.cast_upload = self.cast_volume = None
        self.want_play = False
        self.set_play_icon(False)
        self.seek.set_sensitive(False)
        self.update_position(0)
        self.header.set_subtitle(None)
        self.update_cast_button()
        if self.current:
            self.player.set_state(Gst.State.PAUSED)

    def send_cast(self, operation, callback=None):
        session = self.cast_session
        generation = self.generation

        def completed(result, error):
            if self.closing or session is not self.cast_session:
                return
            if callback:
                callback(result, error)
            elif error and generation == self.generation:
                self.alert("Cookiezi control failed", str(error))

        return session.submit(operation, completed)

    def cast_track(self, path):
        if self.cast_upload:
            self.cast_upload.cancel()
        self.cast_ready = False
        self.header.set_subtitle(f"Casting to {self.cast_session.device.name}")
        generation = self.generation

        def uploaded(_result, error):
            if generation != self.generation:
                return
            self.cast_upload = None
            if error:
                self.cast_session.close()
                self.leave_cast()
                self.alert("Could not cast media", str(error))
                return
            self.cast_ready = True
            self.cast_poll_at = 0
            if not self.want_play:
                self.send_cast(lambda device: device.set_paused(True))
            value = self.volume.get_value()
            self.cast_volume = self.send_cast(lambda device: device.set_volume(value))

        self.cast_upload = self.send_cast(lambda device: device.cast_file(path), uploaded)

    def poll_cast(self):
        now = GLib.get_monotonic_time()
        if self.cast_polling or now < self.cast_poll_at:
            return
        self.cast_poll_at = now + GLib.USEC_PER_SEC
        self.cast_polling = True
        generation = self.generation

        def update(status, error):
            self.cast_polling = False
            if generation != self.generation:
                return
            if error:
                self.cast_session.close()
                self.leave_cast()
                self.alert("Connection to Cookiezi lost", str(error))
                return
            if not status.active:
                self.cast_ready = False
                self.seek.set_sensitive(False)
                self.update_position(0)
                self.next_track(automatic=True)
                return
            self.want_play = not status.paused
            self.set_play_icon(self.want_play)
            if status.duration is not None and status.duration > 0:
                self.duration = status.duration
                self.total.set_text(fmt(self.duration))
            self.seek.set_sensitive(self.duration > 0)
            if status.position is not None and not self.dragging:
                self.update_position(status.position)

        self.send_cast(lambda device: device.status(), update)

    def video_changed(self, *_):
        GLib.idle_add(self.apply_video_state, self.generation)

    def apply_video_state(self, generation):
        if self.current and generation == self.generation and not self.closing and not self.cast_session:
            if self.player.get_property("n-video") > 0:
                self.now_stack.set_visible_child_name("video")
            else:
                self.now_stack.set_visible_child_name("music")
        return False

    def on_message(self, _bus, message):
        if self.closing or self.cast_session:
            return
        if message.type == Gst.MessageType.EOS:
            self.next_track(automatic=True)
        elif message.type == Gst.MessageType.ERROR:
            error, _debug = message.parse_error()
            self.stop()
            self.alert("Playback failed", error.message)
        elif message.type == Gst.MessageType.TAG and self.current:
            tags = message.parse_tag()
            for field, key in (("title", Gst.TAG_TITLE), ("artist", Gst.TAG_ARTIST), ("album", Gst.TAG_ALBUM)):
                value = tag_string(tags, key)
                if value:
                    self.current[field] = value
            self.update_metadata()
            if not self.art_found:
                self.load_art(tags)
        elif message.type == Gst.MessageType.BUFFERING:
            if self.want_play:
                self.player.set_state(Gst.State.PAUSED if message.parse_buffering() < 100 else Gst.State.PLAYING)

    def update_metadata(self):
        t = self.current
        title = t["title"] if t else "Nothing playing"
        artist = t["artist"] if t else "Choose a song or video to begin"
        self.now_title.set_text(title)
        self.now_artist.set_text(artist + ("  ·  " + t["album"] if t and t["album"] != "Unknown album" else ""))
        self.mini_title.set_text(title)
        self.mini_artist.set_text(artist if t else "Select media")
        self.update_cast_button()

    def reset_art(self):
        symbol = "video-x-generic-symbolic" if self.current and self.current["video"] else "audio-x-generic-symbolic"
        self.art_frame.set_size_request(250, 250)
        self.big_art.set_from_icon_name(symbol, Gtk.IconSize.DIALOG)
        self.big_art.set_pixel_size(110)
        self.small_art.set_from_icon_name(symbol, Gtk.IconSize.DIALOG)
        self.small_art.set_pixel_size(27)

    def load_art(self, tags):
        for key in (Gst.TAG_IMAGE, Gst.TAG_PREVIEW_IMAGE):
            try:
                ok, sample = tags.get_sample(key)
                if not ok or not sample:
                    continue
                buf = sample.get_buffer()
                if buf.get_size() > 15 * 1024 * 1024:
                    continue
                loader = GdkPixbuf.PixbufLoader()
                loader.connect("size-prepared", lambda loader, width, height:
                               loader.set_size(*fit_art(width, height, 250)))
                loader.write(buf.extract_dup(0, buf.get_size()))
                loader.close()
                pix = loader.get_pixbuf()
                if pix:
                    self.big_art.set_from_pixbuf(pix)
                    self.art_frame.set_size_request(-1, -1)
                    width, height = fit_art(pix.get_width(), pix.get_height(), 46)
                    self.small_art.set_from_pixbuf(pix.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR))
                    self.art_found = True
                    return
            except (GLib.Error, TypeError, AttributeError):
                continue

    def update_library_columns(self):
        artist_groups = self.page == "Artists" and not self.group
        self.columns[1].set_visible(not self.compact and not artist_groups)
        self.columns[2].set_visible(not self.compact)

    def toggle_sidebar(self, *_):
        if self.is_fullscreen:
            return
        if self.compact:
            self.body.set_visible_child(self.sidebar_pane)
        else:
            self.sidebar_wanted = not self.sidebar_pane.get_visible()
            self.sidebar_pane.set_visible(self.sidebar_wanted)

    def toggle_fullscreen(self, *_):
        if self.is_fullscreen:
            self.unfullscreen()
        else:
            self.navigate("Now playing")
            self.fullscreen()

    def on_window_state(self, _widget, event):
        fullscreen = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)
        if fullscreen == self.is_fullscreen:
            return False
        self.is_fullscreen = fullscreen
        self.header.set_visible(not self.is_fullscreen)
        if self.compact:
            self.body_compact.set_visible_child(self.content_pane)
        self.sidebar_pane.set_visible(not self.is_fullscreen and
                                      (self.compact or self.sidebar_wanted))
        self.update_fullscreen_controls()
        return False

    def update_fullscreen_controls(self, *_):
        overlay = (self.is_fullscreen and self.page == "Now playing"
                   and self.now_stack.get_visible_child_name() == "video")
        parent = self.controls_revealer if overlay else self.root
        if self.transport.get_parent() is parent:
            return
        self.transport.get_parent().remove(self.transport)
        context = self.transport.get_style_context()
        if overlay:
            context.add_class("fullscreen-overlay")
            self.controls_revealer.add(self.transport)
            self.reveal_video_controls()
        else:
            self.cancel_controls_timeout()
            self.controls_hovered = False
            self.controls_revealer.set_reveal_child(False)
            self.main_overlay.set_overlay_pass_through(self.controls_overlay, True)
            context.remove_class("fullscreen-overlay")
            pack(self.root, self.transport)

    def cancel_controls_timeout(self):
        if self.controls_timeout:
            GLib.source_remove(self.controls_timeout)
            self.controls_timeout = 0

    def reveal_video_controls(self):
        if self.transport.get_parent() is not self.controls_revealer:
            return
        self.cancel_controls_timeout()
        was_hidden = not self.controls_revealer.get_reveal_child()
        self.controls_revealer.set_reveal_child(True)
        if was_hidden:
            self.main_overlay.set_overlay_pass_through(self.controls_overlay, False)
        if self.want_play and not (self.controls_hovered or self.dragging):
            self.controls_timeout = GLib.timeout_add(2500, self.hide_video_controls)

    def hide_video_controls(self):
        self.controls_timeout = 0
        self.controls_revealer.set_reveal_child(False)
        self.main_overlay.set_overlay_pass_through(self.controls_overlay, True)
        return GLib.SOURCE_REMOVE

    def on_controls_crossing(self, _widget, event, hovered):
        if event.detail != Gdk.NotifyType.INFERIOR:
            self.controls_hovered = hovered
            self.reveal_video_controls()
        return False

    def video_motion(self, *_):
        self.reveal_video_controls()
        return False

    def video_click(self, _widget, event):
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            self.toggle_fullscreen()
            return True
        self.reveal_video_controls()
        return False

    def on_key(self, _window, event):
        self.reveal_video_controls()
        key = Gdk.keyval_name(event.keyval)
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        focus = self.get_focus()
        if key == "F11" or (key == "f" and ctrl):
            self.toggle_fullscreen()
        elif key == "Escape" and self.is_fullscreen:
            self.unfullscreen()
        elif ctrl and key == "o":
            self.open_dialog()
        elif isinstance(focus, Gtk.Entry):
            return False
        elif key in ("space", "AudioPlay", "AudioPause"):
            if key == "space" and isinstance(focus, Gtk.Button):
                return False
            self.toggle_play()
        elif key == "AudioNext":
            self.next_track()
        elif key == "AudioPrev":
            self.previous()
        elif key in ("Left", "Right") and self.page == "Now playing":
            self.do_seek(self.seek.get_value() + (5 if key == "Right" else -5))
        else:
            return False
        return True

    def open_dialog(self, *_):
        chooser = Gtk.FileChooserDialog(title="Open media", transient_for=self,
                                        action=Gtk.FileChooserAction.OPEN)
        chooser.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Open", Gtk.ResponseType.OK)
        chooser.set_select_multiple(True)
        media = Gtk.FileFilter()
        media.set_name("Audio and video")
        media.add_mime_type("audio/*")
        media.add_mime_type("video/*")
        for suffix in sorted(SUPPORTED):
            media.add_pattern("*" + suffix)
            media.add_pattern("*" + suffix.upper())
        chooser.add_filter(media)
        all_files = Gtk.FileFilter()
        all_files.set_name("All files")
        all_files.add_pattern("*")
        chooser.add_filter(all_files)
        response = chooser.run()
        paths = chooser.get_filenames() if response == Gtk.ResponseType.OK else []
        chooser.destroy()
        if paths:
            self.open_paths(paths)

    def open_paths(self, paths):
        valid = []
        for path in paths:
            p = Path(path).expanduser().resolve()
            if p.is_file():
                name = str(p)
                self.extra_files.add(name)
                self.library.setdefault(name, bare_track(name))
                valid.append(name)
        if valid:
            self.save_settings()
            self.set_queue(valid)
            self.navigate("Now playing")
            self.scan()

    def manage_folders(self, *_):
        dialog = Gtk.Dialog(title="Library folders", transient_for=self, modal=True)
        dialog.add_button("_Close", Gtk.ResponseType.CLOSE)
        dialog.set_default_size(min(510, self.get_allocated_width()), 330)
        content = dialog.get_content_area()
        content.set_border_width(16)
        content.set_spacing(12)
        explanation = label("Resonance searches these folders and their subfolders for audio and video.")
        explanation.set_line_wrap(True)
        pack(content, explanation)
        model = Gtk.ListStore(str)
        for folder in self.folders:
            model.append([folder])
        tree = Gtk.TreeView(model=model)
        renderer = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        tree.append_column(Gtk.TreeViewColumn("Folders", renderer, text=0))
        scroll = Gtk.ScrolledWindow()
        scroll.add(tree)
        pack(content, scroll, True)
        actions = hbox(8)
        add = Gtk.Button(label="Add folder…")
        remove = Gtk.Button(label="Remove selected")
        pack(actions, add)
        pack(actions, remove)
        pack(content, actions)
        def add_folder(*_):
            chooser = Gtk.FileChooserDialog(title="Add media folder", transient_for=dialog,
                                            action=Gtk.FileChooserAction.SELECT_FOLDER)
            chooser.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Add", Gtk.ResponseType.OK)
            if chooser.run() == Gtk.ResponseType.OK:
                path = chooser.get_filename()
                if path and path not in [r[0] for r in model]:
                    model.append([path])
            chooser.destroy()
        def remove_folder(*_):
            _, itr = tree.get_selection().get_selected()
            if itr is not None:
                model.remove(itr)
        add.connect("clicked", add_folder)
        remove.connect("clicked", remove_folder)
        dialog.show_all()
        dialog.run()
        self.folders = [r[0] for r in model]
        dialog.destroy()
        self.save_settings()
        self.scan()

    def scan(self):
        if self.scanning:
            self.rescan_pending = True
            return
        self.scanning = True
        self.scan_label.set_text("Scanning library…")
        folders = list(self.folders)
        extra = list(self.extra_files)
        old = dict(self.cache)
        def worker():
            found = {}
            cache = {}
            error = None
            try:
                discoverer = GstPbutils.Discoverer.new(4 * Gst.SECOND)
                candidates = set(extra)
                for folder in folders:
                    for root, dirs, names in os.walk(folder, followlinks=False):
                        dirs[:] = [d for d in dirs if not d.startswith(".")]
                        for name in names:
                            if Path(name).suffix.lower() in SUPPORTED and not name.startswith("."):
                                candidates.add(str(Path(root, name).resolve()))
                for n, path in enumerate(sorted(candidates)):
                    if self.closing:
                        return
                    try:
                        stat = os.stat(path)
                        stamp = [stat.st_mtime_ns, stat.st_size]
                        entry = old.get(path, {})
                        track = entry["track"] if entry.get("stamp") == stamp else discover(path, discoverer)
                        found[path] = track
                        cache[path] = {"stamp": stamp, "track": track}
                    except (OSError, KeyError):
                        continue
                    if n % 30 == 0:
                        GLib.idle_add(self.scan_progress, len(found), len(candidates))
                try:
                    write_json(CACHE / "library.json", cache)
                except OSError:
                    pass
            except Exception as exc:
                error = str(exc)
            GLib.idle_add(self.scan_done, found, cache, error)
        threading.Thread(target=worker, name="media-discovery", daemon=True).start()

    def scan_progress(self, count, total):
        if not self.closing:
            self.scan_label.set_text(f"Scanning {count}/{total} files…")
        return False

    def scan_done(self, found, cache, error):
        if self.closing:
            return False
        self.scanning = False
        if not error:
            # Keep files added while the background scan was running.
            for path in self.extra_files:
                if path not in found and Path(path).is_file():
                    found[path] = self.library.get(path, bare_track(path))
            self.library = found
            self.cache = cache
            songs = sum(not t["video"] for t in found.values())
            self.scan_label.set_text(f"{songs} songs · {len(found) - songs} videos")
            self.refresh()
        else:
            self.scan_label.set_text("Library scan failed")
            self.alert("Couldn't scan library", error)
        if self.rescan_pending:
            self.rescan_pending = False
            self.scan()
        return False

    def toggle_theme(self, *_):
        dark = not bool(self.settings.get("dark", True))
        self.settings["dark"] = dark
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", dark)
        self.cast_btn.get_child().destroy()
        cookie = cast_icon(dark=dark)
        self.cast_btn.add(cookie)
        cookie.show()
        self.save_settings()

    def alert(self, primary, secondary):
        if self.error_dialog:
            return
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE, text=primary)
        dialog.format_secondary_text(secondary)
        self.error_dialog = dialog
        def close(*_):
            self.error_dialog = None
            dialog.destroy()
        dialog.connect("response", close)
        dialog.show()

    def about(self, *_):
        Gtk.show_about_dialog(self, program_name="Resonance", version="1.0",
                              comments="A local music and video player for GNOME.",
                              logo_icon_name="multimedia-player")

    def on_delete(self, *_):
        self.closing = True
        self.cancel_controls_timeout()
        if self.cast_session:
            self.cast_session.close()
        self.save_settings()
        self.player.set_state(Gst.State.NULL)
        self.bus.remove_signal_watch()
        GLib.source_remove(self.timer)
        return False


class Resonance(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.window = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        Handy.init()
        Gst.init(None)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode("utf-8"))
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self):
        if self.window is None:
            try:
                self.window = PlayerWindow(self)
            except RuntimeError as error:
                dlg = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE,
                                        text="Resonance could not start")
                dlg.format_secondary_text(str(error))
                dlg.run()
                dlg.destroy()
                self.quit()
                return
            self.window.connect("destroy", self.on_window_destroy)
        self.window.present()

    def on_window_destroy(self, *_):
        self.window = None

    def do_open(self, files, _n_files, _hint):
        self.activate()
        if self.window:
            self.window.open_paths([f.get_path() for f in files if f.get_path()])


if __name__ == "__main__":
    sys.exit(Resonance().run(sys.argv))
