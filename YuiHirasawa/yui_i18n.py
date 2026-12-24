# SPDX-License-Identifier: GPL-3.0-or-later
"""Load English-to-localized UI strings at application startup."""

import json
import os
from functools import lru_cache
from pathlib import Path

from velocity import get_choice


@lru_cache(maxsize=None)
def _catalog(component, language):
    if not language.isascii() or not language.isalpha() or language == "en":
        return {}
    # Installed apps carry Locale alongside this module. The shell uses the repository root.
    directory = Path(__file__).resolve().parent
    root = directory / "Locale"
    if not root.is_dir():
        root = directory.parent / "Locale"
    try:
        data = json.loads((root / language / f"{component}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: value for key, value in data.items() if isinstance(value, str) and value.strip()}


# Language-only LANG values have no territory. Keep English terminology
# for English locales even when the territory is in Asia.
_ASIAN_LANGUAGES = set("""
    ar as az bn bo brx ckb doi dv dz fa fil gu he hi hy id ja jv ka kk km kn ko
    kok ks ku ky lo mai ml mn mni mr ms my ne or pa ps sa sat sd si su ta te
    tg th tk tl tr ug ur uz vi yue zh
""".split())
_ASIAN_TERRITORIES = set("""
    AE AF AM AZ BD BH BN BT CN CY GE HK ID IL IN IQ IR JO JP KG KH KP KR KW KZ
    LA LB LK MM MN MO MV MY NP OM PH PK PS QA SA SG SY TH TJ TL TM TR TW UZ VN YE
""".split())


def translator(component):
    locale = os.environ.get("LANG", "").split(".")[0].split("@")[0]
    parts = locale.replace("-", "_").split("_")
    language = parts[0].lower()
    territory = parts[-1].upper() if len(parts) > 1 else ""
    strings = _catalog(component, language)
    locale_prefers_wlan = language not in ("", "en", "c", "posix") and (
        language in _ASIAN_LANGUAGES or territory in _ASIAN_TERRITORIES
    )
    wlan = locale_prefers_wlan or get_choice("use_generic_wlan") == "enabled"

    def translate(english):
        if wlan and "Wi-Fi" in english:
            return strings.get(english, english).replace("Wi-Fi", "WLAN")
        return strings.get(english, english)

    return translate
