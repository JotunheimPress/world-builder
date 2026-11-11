"""World Builder — the scene builder frontend (WB-009). Runs in the browser
(Pyodide + wapyt).

Step A of the WB-009 implementation: plumbing smoke test. Minimal MainWindow
that renders, proves the pytincture serving stack works against our vendored
wheels, and pings ``/api/health``. The generation UI (prompt box, scene JSON
viewer, VRAM-aware disable discipline) lands in Step B per spec §4.
"""
from __future__ import annotations

import asyncio
import json
import js

from wapyt import (
    CellConfig,
    LayoutConfig,
    MainWindow,
    ToolbarButton,
    ToolbarConfig,
    ToolbarSeparator,
    ToolbarText,
    message,
)

APP_ENTRYPOINT = "WorldBuilder"


def spawn(coro, label: str):
    """Run a coroutine detached, but never silently (stack-ui's ui/common.py pattern)."""
    async def _guarded():
        try:
            await coro
        except Exception as e:  # noqa: BLE001 — browser console must see it
            js.console.error(f"spawn[{label}]: {e!r}")
            message(f"{label} failed: {e}")
    return asyncio.ensure_future(_guarded())


class WorldBuilder(MainWindow):
    layout_config = LayoutConfig(rows=[
        CellConfig(id="header", height="auto"),
        CellConfig(id="body", grow=1),
    ])

    def load_ui(self):
        js.document.title = "World Builder"
        self.set_theme("dark" if bool(
            js.window.matchMedia("(prefers-color-scheme: dark)").matches
        ) else "light")

        self.toolbar = self.add_toolbar("header", ToolbarConfig(label="World Builder", items=[
            ToolbarText(id="brand", text="World Builder"),
            ToolbarSeparator(),
            ToolbarButton(id="ping", label="Ping server", icon="mdi-lan-connect",
                          tooltip="GET /api/health — transport smoke test"),
            ToolbarText(id="status", text="backend: unknown"),
        ]))
        self.toolbar.on_click(self._on_toolbar)

        self.attach_html(
            "body",
            "<div style='padding:24px;font-family:sans-serif'>"
            "<h1>World Builder — Step A</h1>"
            "<p>pytincture + wapyt frontend scaffold is live.</p>"
            "<p>Next (Step B): prompt box &rarr; <code>engine.scene_pipeline</code> "
            "&rarr; scene JSON viewer.</p></div>",
        )

    def _on_toolbar(self, p) -> None:
        item = (p or {}).get("id")
        if item == "ping":
            spawn(self._ping(), "ping")

    async def _ping(self):
        from pyodide.http import pyfetch

        try:
            resp = await pyfetch("/api/health")
            data = await resp.json()
            ok = bool(resp.ok) and data.get("ok") is True
        except Exception as e:  # noqa: BLE001 — surface any transport failure
            ok = False
            data = {"error": str(e)}
        self.toolbar.set_text(
            "status", "backend: reachable" if ok else "backend: unreachable")
        message(json.dumps(data) if ok else f"ping failed: {data}")
