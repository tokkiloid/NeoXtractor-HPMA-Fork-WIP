"""
The app's language. Only what is shown changes: names that are saved, searched for in lists or used in file names stay
English, so saved looks work in every language. A text without a translation is shown in English.
"""

from __future__ import annotations

import re

SETTING = "appearance.language"
LANGUAGES = {"en": "English", "zh_CN": "简体中文"}
_current = ["en"]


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

        return TEXTS.get(text, text)
    return text


def shown(text: str) -> str:
    """As tr(), also for a list's own names that end in a number ("Shape 02")."""
    found = tr(text)
    if found == text:
        numbered = re.fullmatch(r"(.*\D) (\d+)", text)
        if numbered is not None and tr(numbered[1]) != numbered[1]:
            return f"{tr(numbered[1])}{numbered[2]}"  # Chinese has no space there
    return found
