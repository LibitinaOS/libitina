# Localization

Yui reads `LANG` at startup. For example, `ja_JP.UTF-8` selects `ja`.
English strings live in the source and are the fallback for unavailable
catalogs and missing translations. No English catalog is needed.

To add a language, create a lowercase language directory here and add a
UTF-8 JSON object for each translated component, such as `ja/yuisettings.json`.
Use the exact English text as the key. Preserve named placeholders such
as `{action}` in translations.

Use `tr("Settings")` for static UI text. Keep internal identifiers, commands,
configuration keys and user-provided names unchanged. Reinstall packaged
applications after editing their catalogs and restart the affected component.

Wireless labels use WLAN for Asian languages and non-English locales with
an Asian territory. Keep Wi-Fi in English source keys. Translate labels before
inserting network names so user-defined names remain unchanged.
