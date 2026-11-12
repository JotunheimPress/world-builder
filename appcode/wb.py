"""World Builder — the scene builder frontend (WB-009). Runs in the browser
(Pyodide + wapyt).

Step B (spec §4): prompt box -> POST /api/generate (BFF -> engine.scene_pipeline)
-> rendered scene view (summary, object table, lights, spawn, navmesh).

Patterns per docs/pytincture-api-cheatsheet.md (all verified in wapyt source):
toolbar.on_click dispatch, sync handlers + spawn() for async work,
attach_html for static layout, direct DOM innerHTML for re-renders.
"""
from __future__ import annotations

import asyncio
import json
import js

from wapyt import (
    CellConfig,
    ColumnConfig,
    DataTable,
    DataTableConfig,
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

    OBJ_COLUMNS = [
        ColumnConfig(id="id", header="ID", width="14%"),
        ColumnConfig(id="name", header="Name", width="26%"),
        ColumnConfig(id="kind", header="Kind", width="12%"),
        ColumnConfig(id="detail", header="Primitive / Meshy prompt", width="30%"),
        ColumnConfig(id="pos", header="Position (m)", align="right", width="11%"),
        ColumnConfig(id="collision", header="Collision", width="7%"),
    ]

    def load_ui(self):
        js.document.title = "World Builder"
        self.set_theme("dark" if bool(
            js.window.matchMedia("(prefers-color-scheme: dark)").matches
        ) else "light")

        self.toolbar = self.add_toolbar("header", ToolbarConfig(label="World Builder", items=[
            ToolbarText(id="brand", text="World Builder"),
            ToolbarSeparator(),
            ToolbarButton(id="ping", label="Ping server", icon="mdi-lan-connect",
                          tooltip="GET /api/health — backend + KoboldCPP reachability"),
            ToolbarText(id="status", text="backend: unknown"),
            ToolbarSeparator(),
            ToolbarButton(id="generate", label="Generate scene", icon="mdi-auto-fix",
                          variant="primary", tooltip="POST /api/generate — prompt -> scene JSON"),
            ToolbarText(id="genstatus", text=""),
        ]))
        self.toolbar.on_click(self._on_toolbar)

        self.attach_html(
            "body",
            "<div style='padding:16px;font-family:sans-serif;display:flex;"
            "flex-direction:column;gap:10px;height:100%;box-sizing:border-box'>"
            "<textarea id='wb-prompt' rows='4' style='width:100%;box-sizing:border-box;"
            "font-family:sans-serif;font-size:14px' placeholder='Describe the scene…'>"
            "A good-sized common room in a fantasy-style tavern with round wooden "
            "tables and 2-3 wooden chairs at each. A large stone fireplace on one "
            "long wall, the main door opposite, a kitchen door on a short wall, "
            "and several windows.</textarea>"
            "<div style='display:flex;gap:12px;align-items:center;font-size:13px'>"
            "<label>seed <input id='wb-seed' type='number' style='width:90px' "
            "placeholder='random'/></label>"
            "<span style='opacity:0.6'>Generate runs the local LLM (30–60 s); "
            "result appears below.</span></div>"
            "<div id='wb-summary'></div>"
            "<div id='wb-objects' style='min-height:180px'></div>"
            "<pre id='wb-detail' style='font-size:12px;background:rgba(127,127,127,0.12);"
            "padding:8px;border-radius:6px;white-space:pre-wrap'></pre></div>",
        )

        self.table = DataTable(
            DataTableConfig(
                columns=self.OBJ_COLUMNS,
                id_field="id",
                selection="single",
                empty_text="No scene yet — describe one above and hit Generate scene.",
            ),
            container=js.document.getElementById("wb-objects"),
        )
        self.table.on_select(self._on_select_object)

    def _on_toolbar(self, p) -> None:
        item = (p or {}).get("id")
        if item == "ping":
            spawn(self._ping(), "ping")
        elif item == "generate":
            spawn(self._generate(), "generate")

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

    # ---- generation flow (spec §4) -------------------------------------

    async def _generate(self):
        from pyodide.http import pyfetch

        prompt = (js.document.getElementById("wb-prompt").value or "").strip()
        if not prompt:
            message("Enter a scene description first.")
            return
        seed_raw = js.document.getElementById("wb-seed").value
        payload: dict = {"prompt": prompt}
        if seed_raw:
            payload["seed"] = int(seed_raw)

        self.toolbar.set_text("genstatus", "generating… (local LLM, 30–60 s)")
        detail_pre = js.document.getElementById("wb-detail")
        detail_pre.textContent = "generating…"
        try:
            resp = await pyfetch(
                "/api/generate", method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps(payload),
            )
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — transport failures surface in UI
            self.toolbar.set_text("genstatus", "failed")
            detail_pre.textContent = ""
            js.console.error(f"generate: {e!r}")
            message(f"generate failed: {e}")
            return

        if not resp.ok or data.get("ok") is not True:
            self.toolbar.set_text("genstatus", "failed")
            detail_pre.textContent = str(data.get("error", f"HTTP {resp.status}"))
            js.console.error(f"generate: {data!r}")
            message(f"generate failed: {data.get('error', resp.status)}")
            return

        self._render_scene(data)
        last = data["generations"][-1] if data.get("generations") else {}
        secs = (last.get("latency_ms") or 0) / 1000.0
        tag = " · repaired" if data.get("repaired") else ""
        self.toolbar.set_text("genstatus", f"done in {secs:.1f}s{tag}")
        message("Scene generated.")

    def _render_scene(self, result: dict) -> None:
        scene = result["scene"]
        room = (scene.get("rooms") or [{}])[0]
        objects = room.get("objects") or []
        self._objects = objects
        size = room.get("size") or {}
        gens = result.get("generations") or []
        last = gens[-1] if gens else {}

        summary = js.document.getElementById("wb-summary")
        bits = [
            f"<b>{scene.get('name', 'Untitled scene')}</b>",
            scene.get("description") or "",
            f"room <code>{room.get('id', '?')}</code> · "
            f"{size.get('x', '?')}×{size.get('y', '?')}×{size.get('z', '?')} m · "
            f"{len(objects)} objects · {len(room.get('lights') or [])} lights"
            f" · seed {last.get('seed', '?')} · truncated {last.get('truncated')}",
        ]
        if result.get("repaired"):
            bits.append("<i>repair round used</i>")
        summary.innerHTML = (
            "<div style='font-size:13px;line-height:1.5'>"
            + "<br>".join(b for b in bits if b) + "</div>")

        rows = []
        for o in objects:
            pos = o.get("position") or {}
            detail = (o.get("meshy_prompt") if o.get("kind") == "custom_model"
                      else o.get("primitive")) or "—"
            rows.append({
                "id": o.get("id", ""),
                "name": o.get("name", ""),
                "kind": o.get("kind", ""),
                "detail": detail,
                "pos": f"({pos.get('x')}, {pos.get('y')}, {pos.get('z')})",
                "collision": o.get("collision", ""),
            })
        self.table.set_rows(rows)

        lines = []
        sp_all = scene.get("player_spawn") or {}
        sp = sp_all.get("position") or {}
        lines.append(
            f"player_spawn: ({sp.get('x')}, {sp.get('y')}, {sp.get('z')}) "
            f"facing {sp_all.get('facing_deg')}°")
        nav = room.get("navmesh_hint") or {}
        lines.append(
            f"navmesh: floor_y={nav.get('floor_y')} walkable={nav.get('walkable_area')}")
        for lt in room.get("lights") or []:
            lp = lt.get("position") or {}
            lines.append(
                f"light {lt.get('id')} [{lt.get('kind')}] "
                f"({lp.get('x')}, {lp.get('y')}, {lp.get('z')}) "
                f"energy={lt.get('energy')} color={lt.get('color')}")
        js.document.getElementById("wb-detail").textContent = "\n".join(lines)

    def _on_select_object(self, row) -> None:
        oid = row.get("id") if isinstance(row, dict) else row
        if not oid or not getattr(self, "_objects", None):
            return
        obj = next((o for o in self._objects if o.get("id") == oid), None)
        if obj is not None:
            js.document.getElementById("wb-detail").textContent = json.dumps(
                obj, indent=2)
