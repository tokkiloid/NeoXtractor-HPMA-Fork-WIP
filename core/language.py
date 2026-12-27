"""
The app's language. Only what is shown changes: names that are saved, searched for in lists or used in file names stay
English, so saved looks work in every language. A text without a translation is shown in English.
"""

from __future__ import annotations

import gzip
import json
import os
import re

SETTING = "appearance.language"
LANGUAGES = {"en": "English", "zh_CN": "简体中文", "zh_TW": "繁體中文"}
_current = ["en"]
_names: dict[str, str] = {}


def known(code) -> str:
    """The language, or English for one the app does not have."""
    return code if code in LANGUAGES else "en"


def use(code) -> None:
    """Show this language in what is opened from now on (what is already open keeps its texts)."""
    _current[0] = known(code)


def current() -> str:
    return _current[0]


def tr(text: str) -> str:
    """The text in the app's language."""
    if current() == "zh_CN":
        from core.language_zh import TEXTS
    elif current() == "zh_TW":
        from core.language_zh_tw import TEXTS
    else:
        return text
    return TEXTS.get(text, text)


def game_names() -> dict[str, str]:
    """
    The names the game's tables don't have in the app's language, by their keys there: the Traditional Chinese ones,
    which only its Taiwan release has. Empty in the other languages.
    """
    if current() != "zh_TW":
        return {}
    if not _names:
        from core.logger import get_logger
        from core.utils import get_application_path

        path = os.path.join(get_application_path(), "data", "creator", "language", "zh_TW.json.gz")
        try:
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                _names.update(json.load(stream))
        except (OSError, ValueError):
            get_logger().warning("Could not read the names in %s", path, exc_info=True)
    return _names


def shown(text: str) -> str:
    """As tr(), also for a list's own names that end in a number ("Shape 02")."""
    found = tr(text)
    if found == text:
        numbered = re.fullmatch(r"(.*\D) (\d+)", text)
        if numbered is not None and tr(numbered[1]) != numbered[1]:
            return f"{tr(numbered[1])}{numbered[2]}"  # Chinese has no space there
    return found
