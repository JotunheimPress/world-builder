"""Shared browser-side helpers (WB-029 slice 3, R-10).

Moved out of wb.py verbatim — the stack-ui convention: name-style imports
(``from ui.common import spawn``), no ``__init__.py`` (namespace package).
"""
from __future__ import annotations

import asyncio

import js

from wapyt.message import toast


def spawn(coro, label: str):
    """Run a coroutine detached, but never silently (stack-ui's ui/common.py pattern).

    Failures log the FULL traceback — a bare repr hid the frame of the
    JsNull failures during the WB-035 live checks."""
    import traceback

    async def _guarded():
        try:
            await coro
        except Exception as e:  # noqa: BLE001 — browser console must see it
            js.console.error(
                f"spawn[{label}]: {e!r}\n" + traceback.format_exc())
            toast(f"{label} failed: {e}")
    return asyncio.ensure_future(_guarded())


def get_el(el_id: str):
    """``getElementById`` with JS-null handling.

    Pyodide wraps JS ``null`` as a JsNull object — a plain ``is not None``
    guard does NOT catch it (WB-026 bug class: the editor pane renders its
    Apply/Remove buttons only when an object is selected, and the JsNull
    lookups crashed _render_editor, which killed _render_plan right after
    it). Returns None when the element is missing.
    """
    el = js.document.getElementById(el_id)
    if el is None or type(el).__name__ == "JsNull":
        return None
    return el


def attr(element, name: str) -> str:
    """``getAttribute`` as a str ('' when missing). ``dataset`` raises in Pyodide."""
    if not element or type(element).__name__ == "JsNull":
        return ""
    value = element.getAttribute(name)
    return str(value) if value else ""


def closest(event, selector: str):
    """``target.closest`` with JS-null handling.

    Pyodide wraps JS ``null`` as a JsNull object — ``closest`` returns JS
    null when nothing matches, so a plain ``is not None`` guard sent EVERY
    history click down the delete branch with an empty id, whose 307
    escalated to the delete-ALL route (WB-035 live bug, 2026-12-03: the
    owner's Restore clicks never reached the restore branch). Returns None
    when nothing matches.
    """
    target = event.target
    if not target or type(target).__name__ == "JsNull" \
            or not hasattr(target, "closest"):
        return None
    found = target.closest(selector)
    if found is None or type(found).__name__ == "JsNull":
        return None
    return found


def container_of(cell):
    """The DOM element of a wapyt layout cell (``get_cell`` returns the cell
    object, whose container the theme foot / trays append into)."""
    return cell.getContainer() if hasattr(cell, "getContainer") else cell
