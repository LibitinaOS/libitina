import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Handy", "1")

from gi.repository import Gtk, Handy

Handy.init()


class Window(Handy.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)

        self.set_title("Peppy")
        self.set_default_size(800, 600)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        header = Handy.HeaderBar()
        header.set_title("Peppy")
        header.set_show_close_button(True)

        box.pack_start(header, False, False, 0)

        self.add(box)
        self.show_all()


class Application(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.libitina.Peppy")

    def do_activate(self):
        window = self.get_active_window()

        if window is None:
            window = Window(self)

        window.present()


if __name__ == "__main__":
    app = Application()
    app.run()