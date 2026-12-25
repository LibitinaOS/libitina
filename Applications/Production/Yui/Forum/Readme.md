# Forum

![Forum browser in TV mode](image.png)

Forum is LibitinaOS's experimental web browser. It uses GTK 3, libhandy, and
WebKitGTK through the WebKit2 4.1 typelib.

Open **Forum** from the application launcher. Nana starts Forum in fullscreen
TV mode through `YUI_INTERFACE=tv`. To preview that interface from a graphical
session, run the following from the repository root.

```sh
Applications/Production/Yui/Forum/launch.sh --tv
```

The launcher also accepts an optional initial URL or search query.

## TV controls

- Use the arrow keys to move between browser controls or page elements. Press
  Enter or OK to activate the focused item.
- Press Menu or F1 to focus the toolbar and enable directional navigation.
- Press F2 to toggle the on-screen keyboard for the address bar or a focused
  page field.
- Press Back to close the keyboard, go back when the page has focus and a
  previous page is available, or return focus to the toolbar.
- Press F11 to toggle fullscreen when using a keyboard.

With the [Raspberry Pi HDMI-CEC service](../../../../Control/CEC/README.md),
the blue and red remote buttons send F1 and F2 respectively.
