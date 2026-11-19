"""World Builder — the scene builder frontend (WB-009). Runs in the browser
(Pyodide + wapyt).

Step B (spec §4): prompt box -> POST /api/generate (BFF -> engine.scene_pipeline)
-> rendered scene view (summary, object table, lights, spawn, navmesh).

Step C (spec A-3 + WB-010 handoff): health poll every 5 s drives the
backend banner — Generate refuses while KoboldCPP is down and the UI
recovers without a reload when it returns; "Send to builder" POSTs
/api/scene/to-builder, dropping the scene JSON into the builder inbox.

Patterns per docs/pytincture-api-cheatsheet.md (all verified in wapyt source):
toolbar.on_click dispatch, sync handlers + spawn() for async work,
attach_html for static layout, direct DOM innerHTML for re-renders.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

import js

from pyodide.ffi import create_proxy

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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._backend_ok: bool | None = None  # None = not probed yet
        self._has_scene = False
        self._scene_name = ""
        # WB-025 manifest editing state (spec R-5): the staging scene JSON
        # (what Send to builder submits), the catalog type list, and the
        # currently selected object id.
        self._scene: dict | None = None
        self._catalog: dict = {}
        self._selected: str | None = None
        self._proxies: list = []  # keep JS→Python callback proxies alive
        # WB-025 Amendment A: UI feedback + Advanced Toolset state
        self._busy = False  # generation/reveal in flight — selection locked
        self._advanced = False  # Advanced Toolset toggle (raw JSON editing)
        self._json_backup: str | None = None  # pre-edit textarea content
        self._gen_started: float | None = None
        self._ticker_id = None
        self._ready_timer = None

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
            ToolbarButton(id="to-builder", label="Send to builder", icon="mdi-export",
                          tooltip="POST /api/scene/to-builder — drop scene JSON into data/scenes_inbox for the Godot builder"),
            ToolbarButton(id="advanced", label="Advanced: OFF",
                          tooltip="Toggle raw-JSON editing of the selected object in the detail pane (edits still validate through the review endpoint)"),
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
            "tables and 2-3 wooden chairs at each. The room is twice as long as it "
            "is wide. A large stone fireplace can be seen along one of the longer "
            "walls, the main door is on the opposite wall, and a kitchen door is on "
            "one of the short walls. There are two windows on the same wall as the "
            "fireplace, one on each side of the fireplace. There are sconces giving "
            "off light on the wall with the main door, one on each side of the "
            "door. There is a chandelier hanging from the middle of the ceiling "
            "that also give off some light.</textarea>"
            "<div style='display:flex;gap:12px;align-items:center;font-size:13px'>"
            "<label>seed <input id='wb-seed' type='number' style='width:90px' "
            "placeholder='random'/></label>"
            "<span style='opacity:0.6'>Generate runs the local LLM (30–60 s); "
            "result appears below.</span></div>"
            "<div id='wb-banner'></div>"
            "<div id='wb-status'></div>"
            "<div id='wb-summary'></div>"
            "<div style='opacity:0.65;font-size:12px'>Click on a row to see "
            "its JSON in the details pane below.</div>"
            "<div id='wb-objects' style='min-height:180px'></div>"
            "<div id='wb-editor' style='border-top:1px solid "
            "rgba(127,127,127,0.3);padding-top:8px'></div>"
            "<pre id='wb-detail' style='font-size:12px;background:rgba(127,127,127,0.12);"
            "padding:8px;border-radius:6px;white-space:pre-wrap'></pre>"
            "<div id='wb-json-editor' style='display:none'></div></div>",
        )

        # Amendment A R-A1: initial lifecycle state
        self._set_gen("Ready (local LLM, 30-60s)")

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

        # A-3: continuous health poll — first check immediately, then 5 s.
        spawn(self._health_loop(), "health")

    def _on_toolbar(self, p) -> None:
        item = (p or {}).get("id")
        if item == "ping":
            spawn(self._check_health(report=True), "ping")
        elif item == "generate":
            spawn(self._generate(), "generate")
        elif item == "to-builder":
            spawn(self._send_to_builder(), "to-builder")
        elif item == "advanced":
            # Amendment A R-A5: gate raw-JSON editing behind the toggle
            self._advanced = not self._advanced
            self.toolbar.set_text(
                "advanced", "Advanced: ON" if self._advanced else "Advanced: OFF"
            )
            self._render_json_pane()

    # ---- Amendment A helpers (R-A1/R-A2/R-A4) ----------------------------

    def _set_gen(self, text: str) -> None:
        self.toolbar.set_text("genstatus", text)

    def _ready(self, *_args) -> None:
        """R-A1 idle state: Ready (local LLM, 30-60s)."""
        self._set_gen("Ready (local LLM, 30-60s)")

    def _schedule_ready(self, secs: int = 30) -> None:
        """R-A1: return to Ready 30 s after completion/failure (user-tuned)."""
        if self._ready_timer is not None:
            js.clearTimeout(self._ready_timer)
        self._ready_timer = js.setTimeout(create_proxy(self._ready), secs * 1000)
        self._proxies.append(self._ready_timer)  # proxy pins the callback

    def _start_ticker(self) -> None:
        """R-A1: 'Generating... (<n>s, local LLM)' so slow runs aren't dead."""
        self._stop_ticker()
        self._gen_started = time.time()

        def _tick() -> None:
            n = int(time.time() - (self._gen_started or time.time()))
            self._set_gen(f"Generating... ({n}s, local LLM)")

        self._ticker_id = js.setInterval(create_proxy(_tick), 1000)
        self._proxies.append(self._ticker_id)

    def _stop_ticker(self) -> None:
        if self._ticker_id is not None:
            js.clearInterval(self._ticker_id)
            self._ticker_id = None

    def _flash(self, text: str, ok: bool | None = True) -> None:
        """R-A4: banner strip verdict. ok=True green, False red, None amber."""
        el = js.document.getElementById("wb-status")
        if el is None:
            return
        if text is None or text == "":
            el.innerHTML = ""
            return
        if ok is None:
            color, border = "rgba(230,170,0,0.18)", "#e6a23c"
        elif ok:
            color, border = "rgba(60,180,90,0.18)", "#3cb45a"
        else:
            color, border = "rgba(230,85,85,0.2)", "#e65555"
        el.innerHTML = (
            f"<div style='padding:6px 12px;border-radius:6px;font-size:13px;"
            f"background:{color};border:1px solid {border}'>{text}</div>"
        )

    # ---- backend state (A-3: banner, guarded Generate, no-reload recovery) ---

    async def _health_loop(self):
        import asyncio as _asyncio

        while True:
            await self._check_health()
            await _asyncio.sleep(5.0)

    async def _check_health(self, report: bool = False):
        from pyodide.http import pyfetch

        try:
            resp = await pyfetch("/api/health")
            data = await resp.json()
            ok = bool(resp.ok) and data.get("ok") is True
            kobold_ok = bool(ok and data.get("kobold_ok"))
        except Exception as e:  # noqa: BLE001 — transport failure = backend down
            ok, kobold_ok, data = False, False, {"error": str(e)}

        was_kobold_ok = self._backend_ok
        self._backend_ok = kobold_ok
        self.toolbar.set_text(
            "status",
            ("backend: kobold up" if kobold_ok else "backend: kobold DOWN")
            if ok else "backend: unreachable",
        )
        self._render_banner(ok, kobold_ok)
        if report:
            message(json.dumps(data) if ok else f"ping failed: {data}")
        elif was_kobold_ok is False and kobold_ok:
            message("KoboldCPP is back — Generate re-enabled (no reload needed).")

    def _render_banner(self, ok: bool, kobold_ok: bool) -> None:
        banner = js.document.getElementById("wb-banner")
        if kobold_ok:
            banner.innerHTML = ""
        elif ok:
            banner.innerHTML = (
                "<div style='padding:8px 12px;border-radius:6px;"
                "background:rgba(255,170,0,0.15);color:#e6a23c;font-size:13px'>"
                "⚠ KoboldCPP unreachable — the GPU may be in game/Blender mode. "
                "Generate is disabled until it returns (checked every 5 s).</div>"
            )
        else:
            banner.innerHTML = (
                "<div style='padding:8px 12px;border-radius:6px;"
                "background:rgba(255,0,0,0.15);color:#e65555;font-size:13px'>"
                "⚠ World Builder backend unreachable at 127.0.0.1:5015 — "
                "start it with <code>python service.py</code>. "
                "This banner clears itself when it returns.</div>"
            )

    # ---- generation flow (spec §4) -------------------------------------

    async def _generate(self):
        from pyodide.http import pyfetch

        if self._backend_ok is False:
            message("KoboldCPP is down — Generate is disabled. It will "
                    "re-enable automatically when the backend returns.")
            return
        prompt = (js.document.getElementById("wb-prompt").value or "").strip()
        if not prompt:
            message("Enter a scene description first.")
            return
        seed_raw = js.document.getElementById("wb-seed").value
        payload: dict = {"prompt": prompt}
        if seed_raw:
            payload["seed"] = int(seed_raw)

        self._busy = True  # R-A3: selection locked until reveal completes
        self._set_gen("Generating... (local LLM, 30-60s)")
        self._start_ticker()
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
            self._stop_ticker()
            self._busy = False
            self._set_gen("Generate failed")
            self._schedule_ready()
            self._flash(f"generate failed: {e}", ok=False)
            js.console.error(f"generate: {e!r}")
            message(f"generate failed: {e}")
            return

        if not resp.ok or data.get("ok") is not True:
            self._stop_ticker()
            self._busy = False
            self._set_gen("Generate failed")
            self._schedule_ready()
            err = data.get("error", f"HTTP {resp.status}")
            self._flash(f"generate failed: {err}", ok=False)
            detail_pre.textContent = str(err)
            js.console.error(f"generate: {data!r}")
            message(f"generate failed: {data.get('error', resp.status)}")
            return

        self._stop_ticker()
        # R-A1: completion wording; R-A2: staged row reveal with amber/green
        self._set_gen("Scene generation complete")
        self._schedule_ready()
        self._render_scene(data, staged=True)
        notes = data.get("catalog_notes") or []
        if notes:
            self._flash(
                "Scene generation complete · catalog: "
                + "; ".join(notes[:3]), ok=True,
            )
        else:
            self._flash("Scene generation complete", ok=True)

    # ---- WB-010 handoff (Step C) ----------------------------------------

    async def _send_to_builder(self):
        from pyodide.http import pyfetch

        if not self._has_scene:
            message("No scene to send — generate one first.")
            return
        # WB-025 R-5: the EDITED staging scene is what builds — not _LAST.
        body = json.dumps({"scene": self._scene}) if self._scene else "{}"
        try:
            resp = await pyfetch(
                "/api/scene/to-builder", method="POST",
                headers={"Content-Type": "application/json"},
                body=body,
            )
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — transport failures surface in UI
            js.console.error(f"to-builder: {e!r}")
            self._flash(f"send to builder failed: {e}", ok=False)
            message(f"send to builder failed: {e}")
            return
        if not resp.ok or data.get("ok") is not True:
            js.console.error(f"to-builder: {data!r}")
            self._flash(
                f"send to builder failed: {data.get('error', resp.status)}",
                ok=False,
            )
            message(f"send to builder failed: {data.get('error', resp.status)}")
            return
        self.toolbar.set_text("genstatus", f"sent: {data['file']} — waiting for build…")
        self._flash(f"Sent to builder: {data['file']} — waiting for build…", ok=None)
        # Poll the outbox for the matching scene-id; the watcher builds
        # asynchronously, so the .tscn path only becomes known here.
        slug = (
            re.sub(r"[^a-z0-9]+", "-", self._scene_name.lower()).strip("-") or "scene"
        )
        for _ in range(15):
            await asyncio.sleep(1.0)
            try:
                poll = await pyfetch("/api/scene/outbox")
                ob = await poll.json()
            except Exception:  # noqa: BLE001 — transient; keep polling
                continue
            sid = ob.get("scene_id")
            if ob.get("ok") and sid and sid.startswith(slug + "-") and ob.get("tscn"):
                self.toolbar.set_text("genstatus", f"built: {sid}")
                self._flash(f"Build complete: {ob.get('dir')}/scene_001.tscn", ok=True)
                message(
                    f"Builder wrote {ob.get('dir')}/scene_001.tscn — copy that "
                    "folder into the Godot template's scenes/ to walk it."
                )
                return
        self.toolbar.set_text("genstatus", "sent (no .tscn within 15 s)")
        self._flash("Scene sent, but no .tscn within 15 s — check the watcher "
                    "and data/scenes_failed/", ok=False)
        message(
            "Scene sent to the inbox, but the builder produced no .tscn "
            "within 15 s — check that `python -m godot_builder watch` is "
            "running and data/scenes_failed/ for rejects."
        )

    def _render_scene(self, result: dict, staged: bool = False) -> None:
        """Render scene state. ``staged=True`` (generation path) reveals
        rows one at a time with amber→green styling (Amendment A R-A2)."""
        self._has_scene = True
        scene = result["scene"]
        self._scene = scene  # WB-025: staging state — edits mutate this
        self._scene_name = scene.get("name") or ""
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

        rows = self._build_rows(objects)
        if staged:
            self._reveal_rows(rows)
        else:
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
        # WB-025: manifest editor follows the scene state
        if not self._catalog:
            spawn(self._fetch_catalog(), "catalog")
        self._render_editor()

    @staticmethod
    def _build_rows(objects: list[dict]) -> list[dict]:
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
        return rows

    def _reveal_rows(self, rows: list[dict]) -> None:
        """Amendment A R-A2: staged reveal — rows appear one at a time
        (~100 ms), amber while loading, green flash fading to the default
        styling. Presentational: the LLM emits the scene as one JSON blob,
        so per-object progress is not observable (streaming note on
        WB-018). Selection stays locked (R-A3) until the last row lands."""
        container = js.document.getElementById("wb-objects")
        if container is not None:
            container.style.transition = "background-color 2s"
            container.style.backgroundColor = "rgba(230,170,0,0.25)"  # amber
        if not rows:
            self._busy = False
            self._render_editor()
            return
        state = {"i": 0}

        def _tick() -> None:
            state["i"] += 1
            self.table.set_rows(rows[: state["i"]])
            if state["i"] >= len(rows):
                js.clearInterval(pid)
                if container is not None:
                    container.style.backgroundColor = "rgba(60,180,90,0.3)"

                    def _fade() -> None:
                        container.style.backgroundColor = ""

                    js.setTimeout(create_proxy(_fade), 1200)
                self._busy = False  # R-A3: unlock
                self._render_editor()

        pid = js.setInterval(create_proxy(_tick), 100)
        self._proxies.append(pid)

    def _on_select_object(self, row) -> None:
        if self._busy:
            return  # R-A3: selection locked during generation/reveal
        oid = row.get("id") if isinstance(row, dict) else row
        if not oid or not getattr(self, "_objects", None):
            return
        obj = next((o for o in self._objects if o.get("id") == oid), None)
        if obj is not None:
            self._selected = oid  # WB-025: selection drives the editor
            self._render_editor()
            self._render_json_pane()
            js.document.getElementById("wb-detail").textContent = json.dumps(
                obj, indent=2)

    # ---- WB-025 manifest editing (spec R-5) -------------------------------

    async def _fetch_catalog(self):
        from pyodide.http import pyfetch

        try:
            resp = await pyfetch("/api/catalog")
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — editor degrades gracefully
            js.console.error(f"catalog: {e!r}")
            return
        if resp.ok and data.get("ok"):
            self._catalog = data.get("types") or {}
            self._render_editor()

    def _current_obj(self) -> dict | None:
        if not self._scene or not self._selected:
            return None
        room = (self._scene.get("rooms") or [{}])[0]
        return next(
            (o for o in room.get("objects") or [] if o.get("id") == self._selected),
            None,
        )

    def _render_editor(self) -> None:
        """Rebuild the edit pane from the staging scene (direct innerHTML,
        per the WB-009 DOM pattern)."""
        box = js.document.getElementById("wb-editor")
        if box is None:
            return
        if not self._scene:
            box.innerHTML = ""
            return
        types = sorted(self._catalog) or ["door", "sconce", "table", "chair"]
        options = "".join(f"<option value='{t}'>{t}</option>" for t in types)
        obj = self._current_obj()
        if obj is not None:
            pos, scale, mount = (
                obj.get("position") or {},
                obj.get("scale") or {},
                obj.get("mount") or {},
            )
            fields = (
                f"<b>{obj.get('name', '?')}</b> <code>{obj.get('id')}</code>"
                + (f" · type {obj['type']}" if obj.get("type") else "")
                + " <div style='display:flex;gap:8px;flex-wrap:wrap;"
                "font-size:13px;margin-top:4px'>"
                + f"<label>x <input id='wb-x' type='number' step='0.1' value='{pos.get('x', 0)}' style='width:70px'></label>"
                + f"<label>z <input id='wb-z' type='number' step='0.1' value='{pos.get('z', 0)}' style='width:70px'></label>"
                + f"<label>sx <input id='wb-sx' type='number' step='0.05' value='{scale.get('x', 1)}' style='width:70px'></label>"
                + f"<label>sy <input id='wb-sy' type='number' step='0.05' value='{scale.get('y', 1)}' style='width:70px'></label>"
                + f"<label>sz <input id='wb-sz' type='number' step='0.05' value='{scale.get('z', 1)}' style='width:70px'></label>"
                + f"<label>mount h <input id='wb-h' type='number' step='0.1' value='{mount.get('height', '')}' style='width:70px'"
                + (" disabled title='object has no mount'" if not mount else "")
                + "></label>"
                + "<button id='wb-apply'>Apply</button>"
                + "<button id='wb-remove'>Remove</button></div>"
            )
        else:
            fields = "<i>click an object row above to edit it</i>"
        box.innerHTML = (
            "<div style='font-size:13px;display:flex;gap:10px;align-items:"
            "center;flex-wrap:wrap'>"
            + fields
            + "<span style='opacity:0.6'>| add object:</span>"
            + f"<select id='wb-add-type'>{options}</select>"
            + "<input id='wb-add-name' placeholder='name (optional)' "
            "style='width:150px'>"
            + "<button id='wb-add'>Add</button></div>"
            + "<div id='wb-review-status' style='font-size:12px;opacity:0.8'>"
            "</div>"
        )
        self._proxies = []
        for bid, fn in (
            ("wb-apply", self._apply_edit),
            ("wb-remove", self._remove_selected),
            ("wb-add", self._add_object),
        ):
            el = js.document.getElementById(bid)
            if el is not None:
                self._proxies.append(create_proxy(fn))
                el.addEventListener("click", self._proxies[-1])
        self._render_json_pane()

    # ---- Amendment A R-A5: Advanced Toolset (raw JSON editing) ------------

    def _render_json_pane(self) -> None:
        """Show the editable JSON pane only when Advanced is ON and an
        object is selected (spec R-A5). The edit pane REPLACES the read-only
        detail pane — same screen footprint, no extra panel."""
        box = js.document.getElementById("wb-json-editor")
        detail = js.document.getElementById("wb-detail")
        if box is None:
            return
        obj = self._current_obj()
        if not (self._advanced and obj is not None and self._scene):
            box.style.display = "none"
            box.innerHTML = ""
            if detail is not None:
                detail.style.display = ""
            return
        if detail is not None:
            detail.style.display = "none"
        self._json_backup = json.dumps(obj, indent=2)
        box.style.display = ""
        box.innerHTML = (
            "<div style='font-size:12px;opacity:0.7;margin-bottom:4px'>Advanced "
            "toolset — the detail pane is now an edit pane for this object's "
            "JSON (validated on Apply; invalid JSON never reaches the build):</div>"
            "<textarea id='wb-json-text' rows='14' style='width:100%;"
            "box-sizing:border-box;font-family:monospace;font-size:12px'>"
            + self._json_backup + "</textarea>"
            "<div style='margin-top:4px'>"
            "<button id='wb-json-apply'>Apply JSON</button> "
            "<button id='wb-json-revert'>Revert</button></div>"
        )
        self._proxies.append(create_proxy(self._apply_json))
        self._proxies.append(create_proxy(self._revert_json))
        js.document.getElementById("wb-json-apply").addEventListener(
            "click", self._proxies[-2]
        )
        js.document.getElementById("wb-json-revert").addEventListener(
            "click", self._proxies[-1]
        )

    def _apply_json(self, *_) -> None:
        obj = self._current_obj()
        if obj is None or not self._scene:
            return
        raw = js.document.getElementById("wb-json-text").value
        try:
            parsed = json.loads(raw)
        except Exception as e:  # noqa: BLE001 — malformed JSON never adopted
            self._flash(f"invalid JSON — not adopted: {e}", ok=False)
            return
        if not isinstance(parsed, dict):
            self._flash("invalid JSON — object must be a JSON object", ok=False)
            return
        old_id = obj.get("id")
        objects = self._scene["rooms"][0].get("objects") or []
        for i, o in enumerate(objects):
            if o is obj or o.get("id") == old_id:
                objects[i] = parsed
                break
        self._selected = parsed.get("id", self._selected)
        self._json_backup = json.dumps(parsed, indent=2)
        spawn(self._review(), "review")

    def _revert_json(self, *_) -> None:
        ta = js.document.getElementById("wb-json-text")
        if ta is not None and self._json_backup is not None:
            ta.value = self._json_backup
            self._flash("JSON edit reverted — nothing applied", ok=None)

    def _set_status(self, text: str, bad: bool = False) -> None:
        el = js.document.getElementById("wb-review-status")
        if el is not None:
            el.textContent = text
            el.style.color = "#e65555" if bad else ""

    @staticmethod
    def _num(el_id: str, default: float) -> float:
        raw = js.document.getElementById(el_id).value
        try:
            return float(raw)
        except (TypeError, ValueError):
            return default

    def _apply_edit(self, *_) -> None:
        obj = self._current_obj()
        if obj is None:
            return
        obj["position"]["x"] = self._num("wb-x", obj["position"].get("x", 0.0))
        obj["position"]["z"] = self._num("wb-z", obj["position"].get("z", 0.0))
        obj["scale"]["x"] = self._num("wb-sx", obj["scale"].get("x", 1.0))
        obj["scale"]["y"] = self._num("wb-sy", obj["scale"].get("y", 1.0))
        obj["scale"]["z"] = self._num("wb-sz", obj["scale"].get("z", 1.0))
        h_el = js.document.getElementById("wb-h")
        if obj.get("mount") and h_el is not None and h_el.value != "":
            obj["mount"]["height"] = self._num("wb-h", obj["mount"]["height"])
        self._flash("applying…", ok=None)  # R-A4 in-flight feedback
        spawn(self._review(), "review")

    def _remove_selected(self, *_) -> None:
        obj = self._current_obj()
        if obj is None or not self._scene:
            return
        room = self._scene["rooms"][0]
        oid = obj["id"]
        # D-2: exclusion of a referenced object is BLOCKED, not cascaded —
        # objects associated with it and lights parented to it.
        dependents = [o["id"] for o in room.get("objects") or []
                      if o.get("parent_id") == oid]
        dependents += [lt["id"] for lt in room.get("lights") or []
                       if lt.get("parent_id") == oid]
        if dependents:
            self._flash(
                f"cannot remove '{oid}' — referenced by: "
                f"{', '.join(dependents)}. Remove those first.", ok=False,
            )
            message(
                f"Cannot remove '{oid}' — referenced by: "
                f"{', '.join(dependents)}. Remove those first."
            )
            return
        room["objects"] = [o for o in room.get("objects") or []
                           if o.get("id") != oid]
        self._selected = None
        self._flash("applying…", ok=None)
        spawn(self._review(), "review")

    def _add_object(self, *_) -> None:
        if not self._scene:
            return
        t = js.document.getElementById("wb-add-type").value
        entry = self._catalog.get(t)
        if entry is None:
            message("Catalog not loaded yet — cannot prefill an object.")
            return
        room = self._scene["rooms"][0]
        objects = room.setdefault("objects", [])
        if len(objects) >= 24:
            message("Scene is at the 24-object cap — remove something first.")
            return
        base = re.sub(r"[^a-z0-9_]+", "_", t.lower()).strip("_") or "object"
        oid, n = base, 2
        existing = {o.get("id") for o in objects}
        while oid in existing:
            oid = f"{base}_{n}"
            n += 1
        w, h, th = entry.get("default_scale") or [1.0, 1.0, 1.0]
        obj: dict = {
            "id": oid,
            "name": (
                (js.document.getElementById("wb-add-name").value or "").strip()
                or t.replace("_", " ").title()
            ),
            "type": t,
            "kind": entry.get("kind") or "primitive",
            "primitive": entry.get("primitive") or "CubeMesh",
            "meshy_prompt": None,
            "position": {"x": 0.0, "y": 0.0, "z": 0.0},
            "rotation_deg": {"x": 0.0, "y": 0.0, "z": 0.0},
            "scale": {"x": w, "y": h, "z": th},
            "collision": entry.get("collision") or "box",
        }
        dm = entry.get("default_mount")
        if dm:
            anchor, relation, height = dm
            obj["mount"] = {
                "anchor": anchor,
                "relation": relation,
                "offset_along": 0.0,
                "height": height,
            }
        if entry.get("clearance") and entry["clearance"] != 0.05:
            obj["clearance"] = entry["clearance"]
        objects.append(obj)
        self._selected = oid
        self._flash("applying…", ok=None)
        spawn(self._review(), "review")

    async def _review(self):
        """POST the staging scene for validation + catalog application —
        the live "will build" state (spec R-5)."""
        from pyodide.http import pyfetch

        if not self._scene:
            return
        try:
            resp = await pyfetch(
                "/api/scene/review", method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"scene": self._scene}),
            )
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — transport failures surface
            self._set_status(f"review failed: {e}", bad=True)
            self._flash(f"review failed: {e}", ok=False)
            return
        if not resp.ok or data.get("ok") is not True:
            issues = data.get("issues") or [data.get("error", f"HTTP {resp.status}")]
            self._set_status("WILL NOT BUILD: " + "; ".join(issues[:4]), bad=True)
            self._flash(
                "WILL NOT BUILD: " + "; ".join(issues[:4]), ok=False,
            )
            return
        self._scene = data["scene"]  # adopt the catalog-applied scene
        self._render_scene({"scene": self._scene})
        notes = data.get("notes") or []
        summary = "will build ✓" + (f" · {'; '.join(notes[:3])}" if notes else "")
        self._set_status(summary)
        self._flash(summary, ok=True)
