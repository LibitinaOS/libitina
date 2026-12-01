# Deletescape UI Theme Installer

Run `./launch.sh` on Linux with Python 3, PyGObject and GTK 3.24 installed
(Debian: `python3-gi gir1.2-gtk-3.0`; Alpine: `py3-gobject3 gtk+3.0`).
The app has one button to install or update the GTK 3 and GTK 4 themes for the current user,
without root privileges. The repository's `Applications/install.py` automatically
includes this app and all bundled theme assets.

Themes are installed in `$XDG_DATA_HOME/themes` (default `~/.local/share/themes`).
Select `DeletescapeUi` (light) or `DeletescapeUi-Dark` in your desktop's appearance
settings after installation. Installation does not change your selected theme or
GTK configuration. Existing installations of these two themes are replaced.
Both toolkits load `gtk-dark.css` when an app requests the dark variant.

```sh
GTK_THEME=DeletescapeUi gtk3-demo
GTK_THEME=DeletescapeUi-Dark gtk4-demo
GTK_THEME=DeletescapeUi:dark gtk4-demo
```

The themes translate the named `LIGHT_PALETTE` and `DARK_PALETTE` and widget
styles from `dele2/dsui_qss_gen.py`: #FF00AA accents, flat surfaces, thin borders,
2px buttons/inputs, 4px cards, rounded sliders and switches. GTK 4 uses
the bundled GTK stylesheet for standard widget layout, with Deletescape UI
styles for controls including dropdowns, popover menus, list views, and titlebar
buttons. Libadwaita apps manage their appearance through libadwaita's style
manager.

To regenerate the committed theme files after editing the palette or rules:
`python3 generate_themes.py`. No Qt or external source checkout is needed.

See the GTK theme lookup documentation for
[GTK 3](https://docs.gtk.org/gtk3/class.CssProvider.html) and
[GTK 4](https://docs.gtk.org/gtk4/class.CssProvider.html).
