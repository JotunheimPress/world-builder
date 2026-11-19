"""Colour themes for World Builder (WB-029 slice 3, R-12) — the way Whimsy does it.

Adapted from stack-ui's ``ui/themes.py`` so the two apps read as one family: the
same five dark colourways shared with Whimsy (Bone, Ember, Moss, Dusk, Harbor)
plus the light Daylight. Every colour is a CSS variable set by
``<html data-sutheme="…">`` (static/wb.css); World Builder's existing inline
styles keep precedence, so the theme restyles the document base and any element
that opts into the variables.

The choice is a per-browser convenience kept in localStorage — there are no
accounts here. With nothing stored, the page follows the OS: Harbor when it
prefers dark, Daylight when light. Storage can be missing or throw (private
windows, blocked site data), so every access is guarded and the page still
renders with the default.
"""
from __future__ import annotations

import js

# (id, label, swatch colour, dark?)
THEMES = [
    ("bone", "Bone", "#f5f1e8", True),
    ("ember", "Ember", "#e8a33d", True),
    ("moss", "Moss", "#9ec978", True),
    ("dusk", "Dusk", "#b79df0", True),
    ("harbor", "Harbor", "#7fb4d8", True),
    ("daylight", "Daylight", "#2563eb", False),
]
KEY = "wb.theme"
_BY_ID = {t[0]: t for t in THEMES}


def _stored() -> str:
    try:
        v = js.window.localStorage.getItem(KEY)
        return str(v) if v else ""
    except Exception:  # noqa: BLE001 - storage blocked or unavailable
        return ""


def _store(theme: str) -> None:
    try:
        js.window.localStorage.setItem(KEY, theme)
    except Exception:  # noqa: BLE001
        pass


def default() -> str:
    try:
        dark = bool(js.window.matchMedia("(prefers-color-scheme: dark)").matches)
    except Exception:  # noqa: BLE001
        dark = True
    return "harbor" if dark else "daylight"


def current() -> str:
    t = _stored()
    return t if t in _BY_ID else default()


def apply(app, theme: str, remember: bool = False) -> str:
    """Paint ``theme`` (falls back to the default) and tell wapyt whether it is dark."""
    theme = theme if theme in _BY_ID else default()
    js.document.documentElement.setAttribute("data-sutheme", theme)
    app.set_theme("dark" if _BY_ID[theme][3] else "light")
    if remember:
        _store(theme)
    label = js.document.getElementById("wb-theme-name")
    if label:
        label.textContent = _BY_ID[theme][1]
    for el in js.document.querySelectorAll(".wb-swatch"):
        el.classList.toggle("on", str(el.getAttribute("data-theme")) == theme)
    return theme


def picker_html() -> str:
    swatches = "".join(
        f'<button class="wb-swatch" data-theme="{t}" title="{label}" aria-label="{label} theme">'
        f'<i style="background:{dot}"></i></button>'
        for t, label, dot, _ in THEMES)
    return (f'<div class="wb-themes"><span>Theme</span>'
            f'<b id="wb-theme-name"></b><span class="wb-swatches">{swatches}</span></div>')
