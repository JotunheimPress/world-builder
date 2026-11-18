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
            "<div id='wb-summary'></div>"
            "<div style='opacity:0.65;font-size:12px'>Click on a row to see "
            "its JSON in the details pane below.</div>"
            "<div id='wb-objects' style='min-height:180px'></div>"
            "<div id='wb-editor' style='border-top:1px solid "
            "rgba(127,127,127,0.3);padding-top:8px'></div>"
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
        notes = data.get("catalog_notes") or []
        if notes:
            self._set_status("catalog: " + "; ".join(notes[:4]))
        last = data["generations"][-1] if data.get("generations") else {}
        secs = (last.get("latency_ms") or 0) / 1000.0
        tag = " · repaired" if data.get("repaired") else ""
        self.toolbar.set_text("genstatus", f"generated ✓ in {secs:.1f}s{tag}")
        message("Scene generated.")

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
            message(f"send to builder failed: {e}")
            return
        if not resp.ok or data.get("ok") is not True:
            js.console.error(f"to-builder: {data!r}")
            message(f"send to builder failed: {data.get('error', resp.status)}")
            return
        self.toolbar.set_text("genstatus", f"sent: {data['file']} — waiting for build…")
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
                message(
                    f"Builder wrote {ob.get('dir')}/scene_001.tscn — copy that "
                    "folder into the Godot template's scenes/ to walk it."
                )
                return
        self.toolbar.set_text("genstatus", "sent (no .tscn within 15 s)")
        message(
            "Scene sent to the inbox, but the builder produced no .tscn "
            "within 15 s — check that `python -m godot_builder watch` is "
            "running and data/scenes_failed/ for rejects."
        )

    def _render_scene(self, result: dict) -> None:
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
        # WB-025: manifest editor follows the scene state
        if not self._catalog:
            spawn(self._fetch_catalog(), "catalog")
        self._render_editor()

    def _on_select_object(self, row) -> None:
        oid = row.get("id") if isinstance(row, dict) else row
        if not oid or not getattr(self, "_objects", None):
            return
        obj = next((o for o in self._objects if o.get("id") == oid), None)
        if obj is not None:
            self._selected = oid  # WB-025: selection drives the editor
            self._render_editor()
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
            message(
                f"Cannot remove '{oid}' — referenced by: "
                f"{', '.join(dependents)}. Remove those first."
            )
            return
        room["objects"] = [o for o in room.get("objects") or []
                           if o.get("id") != oid]
        self._selected = None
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
            return
        if not resp.ok or data.get("ok") is not True:
            issues = data.get("issues") or [data.get("error", f"HTTP {resp.status}")]
            self._set_status("WILL NOT BUILD: " + "; ".join(issues[:4]), bad=True)
            return
        self._scene = data["scene"]  # adopt the catalog-applied scene
        self._render_scene({"scene": self._scene})
        notes = data.get("notes") or []
        self._set_status(
            "will build ✓" + (f" · {'; '.join(notes[:3])}" if notes else "")
        )
