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

WB-029 slice 4: generation runs through the bff.generate @bff_stream —
real pass progress + heartbeat ticks, terminal result event.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import time

import js

from pyodide.ffi import create_proxy

from wapyt import (
    CellConfig,
    LayoutConfig,
    MainWindow,
    SidebarConfig,
    SidebarHeading,
    SidebarItem,
    ToolbarButton,
    ToolbarConfig,
    ToolbarSeparator,
    ToolbarText,
)

from ui.common import attr, closest, container_of, get_el, spawn
from ui.plan_view import PlanView
from ui.themes import apply as apply_theme
from ui.themes import current as current_theme
from ui.themes import picker_html
from bff.creator import Creator
from bff.files import Files
from bff.map import Map
from bff.generate import Generate

# NB: wapyt ships notifications as the SUBPACKAGE wapyt.message; the
# package root does NOT re-export the callables (and `from wapyt import
# message` binds the subpackage, not a function — the WB-031 bug class).
from wapyt.message import toast

APP_ENTRYPOINT = "WorldBuilder"


def _esc(text) -> str:
    """HTML-escape for interview-rendered strings (labels, answers)."""
    return (str(text or "").replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


class WorldBuilder(MainWindow):
    layout_config = LayoutConfig(rows=[
        CellConfig(id="header", height="auto"),
        CellConfig(id="body", grow=1, cols=[
            CellConfig(id="nav", width="224px"),
            CellConfig(id="main", width="100%"),
        ]),
    ])

    SCREENS = ("create", "scene", "plan", "confirm", "history")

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
        self._ready_timer = None
        # WB-030 R-4.2 (amended 2026-11-22, user feedback): auto second
        # opinions are ALWAYS ON — the checkbox is gone. Identical prompt
        # skips the repeat opinion (same scene, no new opinion needed).
        self._last_auto_id: str | None = None  # prompt|seed identity (WB-030)
        # WB-040: the guided interview — the project dir it belongs
        # to, the live state, the server-sent aspect labels, the
        # review payload, and the busy guard
        self._creator_project: str | None = None
        self._creator_state: dict | None = None
        self._creator_labels: dict = {}
        self._creator_review: dict | None = None
        self._creator_busy = False
        # WB-040 R-7b: in-progress interviews found on a cold load
        self._creator_pendings: list = []
        # R-7d: saved (completed) interviews, with their definitions
        self._creator_completed: list = []
        # an error halts the auto-fetch chain until the user acts again
        self._creator_halt = False
        # WB-041: the explorer's slideshow + delete-armed state
        self._files_slides: dict = {}
        # the pending confirm-modal action (history delete etc.)
        self._confirm_action: dict | None = None       # folder -> [file entries]
        self._files_slide_folder: str | None = None
        self._files_slide_i = 0
        self._files_armed: str | None = None
        self._needs_placement: list[dict] = []  # WB-031 R-2.2 (needs tray)
        # WB-031 R-3 (user feedback): history screen state — the generation
        # this staging scene came from (sent to the builder with Build so the
        # history row can show where the scene was written), the current
        # page, expanded row ids, and cached full payloads for expansion.
        self._current_history_id: str | None = None
        self._history_page = 0
        self._history_expanded: set[str] = set()
        self._history_items: list[dict] = []
        self._history_full: dict[str, dict] = {}
        # WB-026 plan view state: resolved transforms (spec R-1), drag state
        self._resolved: dict = {}
        self._drag: dict | None = None
        self._ghost: dict | None = None
        self.plan = PlanView()
        self.confirm_view = PlanView(canvas_id="wb-confirm-canvas")
        # WB-035 R-2: drawio pane state (embed bridge, R-2.2)
        self._drawio_ready = False
        self._drawio_xml = ""
        self._last_pane_xml = ""   # last autosaved pane XML (authoritative map)
        # WB-035 user data root: the user's Title (project folder name) and
        # the pending PNG export at Accept (R-2.3 amendment / user root)
        self._project_title = ""
        self._pending_save = False
        self._interpretation = "loose"  # WB-036 R-7: Strict/Loose (default Loose)
        # the Title field pre-fills "Sample Scene" (the default prompt is a
        # sample); restores and generations overwrite it from the payload
        self._project_title = "Sample Scene"
        self.screen_id = ""

    def load_ui(self):
        js.document.title = "World Builder"
        # WB-029 R-12: stylesheet + theme (Whimsy palettes, per-browser in localStorage).
        link = js.document.createElement("link")
        link.rel = "stylesheet"
        link.href = "/static/wb.css"
        js.document.head.appendChild(link)
        apply_theme(self, current_theme())

        self.toolbar = self.add_toolbar("header", ToolbarConfig(label="World Builder", items=[
            ToolbarText(id="brand", text="World Builder"),
            ToolbarSeparator(),
            ToolbarButton(id="ping", label="Ping server", icon="mdi-lan-connect",
                          tooltip="GET /api/health — backend + KoboldCPP reachability"),
            ToolbarButton(id="diag", label="Diag",
                          tooltip="Self-check: DOM elements, plan module, scene state, plan render"),
            ToolbarText(id="status", text="backend: unknown"),
            ToolbarSeparator(),
            ToolbarText(id="genstatus", text=""),
        ]))
        self.toolbar.on_click(self._on_toolbar)

        # WB-031 R-1: left navigation pane (stack-ui shape) + theme foot.
        self.sidebar = self.add_sidebar("nav", SidebarConfig(
            collapse_button=True,
            active="create",
            items=[
                SidebarHeading(label="Builder"),
                SidebarItem(id="create", label="Guided Scene",
                            icon="mdi-chat-question-outline"),
                SidebarItem(id="plan", label="Plan", icon="mdi-vector-square"),
                SidebarItem(id="confirm", label="Confirm", icon="mdi-clipboard-check-outline"),
                SidebarItem(id="history", label="History", icon="mdi-history"),
            ],
        ))
        self.sidebar.on_select(lambda p: self.go((p or {}).get("id") or "create"))
        # WB-031 amendment (user feedback 2026-11-22): theme swatches live at
        # the FAR RIGHT of the header toolbar row — the sidebar foot clipped
        # them (only four of the six swatches were visible). The toolbar's
        # JS widget may not have mounted its .wapyt-toolbar host yet when
        # load_ui runs, and a missed querySelector comes back as JsNull (the
        # WB-026 crash class) — so mount with a proper guard and retry.
        self._mount_theme_picker()
        self._proxies.append(create_proxy(self._mount_theme_picker))
        for delay in (150, 500, 1500):
            js.setTimeout(self._proxies[-1], delay)
        apply_theme(self, current_theme())

        self.attach_html(
            "main",
            "<div style='padding:16px;font-family:sans-serif;display:flex;"
            "flex-direction:column;gap:10px;height:100%;box-sizing:border-box'>"
            "<div id='wb-title-row' style='display:flex;gap:10px;"
            "align-items:center;flex-wrap:wrap'>"
            "<label for='wb-title' style='font-size:13px'><b>Title</b></label>"
            "<input id='wb-title' value='Sample Scene' style='width:300px;font-size:13px' "
            "title='becomes the project folder name under "
            "~/jotunheimPress/world-builder/'>"
            "<label title='Strict: the verification pass feeds objects the request "
            "does not imply into the claim-driven repair (they are never "
            "silently deleted). Loose: extras are reported in the notes but "
            "kept. Default Loose.'>interpretation <select id='wb-interpretation' "
            "style='font-size:13px'><option value='loose'>Loose</option>"
            "<option value='strict'>Strict</option></select></label>"
            "<label title='The seed steers the LLM&apos;s word-choice randomness during the intent read. Same prompt + same seed = the same scene. Blank = fresh randomness each run. Negative and positive values behave identically — it is just a number, there is no &quot;fewer objects&quot; mode.'>seed <input id='wb-seed' type='number' style='width:90px' "
            "placeholder='random'/></label>"
            "<span style='flex:1'></span></div>"
            "<div id='wb-banner'></div>"
            "<div id='wb-screen-scene'>"
            "<div id='wb-status'></div>"
            "<div id='wb-summary'></div>"
            "</div>"
            "<div id='wb-screen-create' style='display:none'>"
            "<div id='wb-create-body' style='padding:4px 2px'></div></div>"
            "<div id='wb-screen-plan' style='display:none'>"
            "<div style='display:flex;gap:8px;align-items:center;flex-wrap:wrap;"
            "margin:6px 0'>"
            "<button id='wb-accept' title='accept the current scene' "
            "style='padding:6px 14px'>Accept</button>"
            "<span id='wb-review-status' style='font-size:12px'></span>"
            "<span style='opacity:0.6'>validate the staging scene, then confirm</span>"
            "<span style='flex:1'></span></div>"
            "<div id='wb-plan-box'>"
            "<div style='font-size:13px;display:flex;gap:8px;align-items:center;"
            "margin-top:6px'><b>Plan pane</b>"
            "<span style='opacity:0.6'>draw.io embed — drag, rotate and "
            "resize here; edits apply back to the scene automatically"
            "</span></div>"
            "<div id='wb-plan-pane' style='height:560px;border:1px solid "
            "rgba(127,127,127,0.3);border-radius:6px;overflow:hidden'>"
            "</div></div>"
            "<div style='opacity:0.65;font-size:12px'>Object layout is edited "
            "in the draw.io pane above — this table is a read-only manifest."
            "</div>"
            "<div id='wb-objects' style='min-height:180px'></div>"
            "<div id='wb-detail-header' style='font-size:12px;display:flex;"
            "align-items:center;gap:6px'>"
            "<span style='opacity:0.6'>selected object JSON (read-only) — "
            "layout edits happen in the pane</span></div>"
            "<pre id='wb-detail' style='font-size:12px;background:rgba(127,127,127,0.12);"
            "padding:8px;border-radius:6px;white-space:pre-wrap'></pre>"
            "</div>"
            "<div id='wb-screen-confirm' style='display:none'>"
            "<div style='font-size:13px;display:flex;gap:8px;align-items:center;"
            "margin:6px 0'><b>Confirm</b>"
            "<span style='opacity:0.6'>static check of what will build</span>"
            "<span style='flex:1'></span>"
            "<span style='opacity:0.6'>Map notes:</span>"
            "<input id='wb-map-notes' style='padding:4px 8px;width:170px' "
            "title='Optional extra style/mood context appended to the "
            "battlemap prompt (WB-039 R-2.6)' placeholder='e.g. dusk, rainy'>"
            "<button id='wb-build-map' style='padding:6px 14px'>Map</button>"
            "<button id='wb-build' style='padding:6px 14px'>3D Scene</button></div>"
            "<img id='wb-confirm-battlemap' style='display:none;max-width:100%;"
            "border:1px solid rgba(127,127,127,0.3);border-radius:6px'>"
            "<img id='wb-confirm-plan' style='display:none;max-width:100%;"
            "border:1px solid rgba(127,127,127,0.3);border-radius:6px'>"
            "<div id='wb-confirm-nomap' style='display:none;font-size:13px;"
            "opacity:0.75;padding:8px'>No saved map yet — go back to Plan and "
            "Accept the map.</div>"
            "<canvas id='wb-confirm-canvas' width='720' height='420' "
            "style='width:100%;border:1px solid rgba(127,127,127,0.3);"
            "border-radius:6px'></canvas>"
            "<div id='wb-confirm-table' style='margin-top:8px'></div></div>"
            "<div id='wb-screen-history' style='display:none'>"
            "<div style='font-size:13px;display:flex;gap:8px;align-items:center;"
            "margin:6px 0'><b>History</b>"
            "<span style='opacity:0.6'>past scenes - restore into the plan view</span></div>"
            "<div id='wb-history-list'></div></div>"
            "<div id='wb-files-overlay' style='display:none;position:fixed;"
            "inset:0;background:rgba(0,0,0,0.5);z-index:9999'>"
            "<div id='wb-files-overlay-box' style='position:absolute;top:50%;"
            "left:50%;transform:translate(-50%,-50%);max-width:900px;"
            "width:92%;max-height:80vh;overflow:auto;background:"
            "rgba(24,24,28,0.97);color:#eee;border:1px solid "
            "rgba(127,127,127,0.4);border-radius:8px;padding:14px;"
            "box-shadow:0 8px 30px rgba(0,0,0,0.5)'></div></div>"
            "<div id='wb-confirm-overlay' style='display:none;position:fixed;"
            "inset:0;background:rgba(0,0,0,0.5);z-index:10000'>"
            "<div id='wb-confirm-box' style='position:absolute;top:38%;"
            "left:50%;transform:translate(-50%,-50%);max-width:520px;"
            "width:80%;background:rgba(24,24,28,0.97);color:#eee;border:1px "
            "solid rgba(127,127,127,0.4);border-radius:8px;padding:16px;"
            "box-shadow:0 8px 30px rgba(0,0,0,0.5)'></div></div></div>",
        )

        # Amendment A R-A1: initial lifecycle state
        self._set_gen("Ready (local LLM, 30-60s)")

        # WB-031 (user feedback): the object table is plain HTML with
        # delegated row clicks — the wapyt DataTable's on_select never fired
        # for rows rendered inside a hidden screen container.
        objects_host = get_el("wb-objects")
        if objects_host is not None:
            self._proxies.append(create_proxy(self._on_objects_click))
            objects_host.addEventListener("click", self._proxies[-1])

        # WB-035: the Title field names the project folder in the user data
        # root (~/jotunheimPress/world-builder/<project>/)
        # WB-036 R-7: the interpretation toggle (Loose default)
        interp = get_el('wb-interpretation')
        if interp is not None:
            self._proxies.append(create_proxy(self._on_interpretation))
            interp.addEventListener('change', self._proxies[-1])

        title_input = get_el("wb-title")
        if title_input is not None:
            self._proxies.append(create_proxy(self._on_title_input))
            title_input.addEventListener("input", self._proxies[-1])

        # WB-031 (user feedback): delegated clicks on the history list
        # (per-row Delete / Restore / Delete all). _on_history_click is
        # defined below — registering a missing method here is the same
        # browser-entrypoint crash class as the _on_apply bug.
        history_host = get_el("wb-history-list")
        if history_host is not None:
            self._proxies.append(create_proxy(self._on_history_click))
            history_host.addEventListener("click", self._proxies[-1])
        # WB-040 R-7.3 (amended): the guided screen IS the landing screen —
        # its enter hook fires from go(); the panel's clicks are delegated
        # on its container (the history-list pattern).
        create_host = get_el("wb-create-body")
        if create_host is not None:
            self._proxies.append(create_proxy(self._on_create_click))
            create_host.addEventListener("click", self._proxies[-1])

        # WB-041: the floating preview overlay's buttons (the file tree
        # itself lives inside the history rows and routes through
        # _on_history_click)
        overlay = get_el("wb-files-overlay")
        if overlay is not None:
            self._proxies.append(create_proxy(self._on_files_click))
            overlay.addEventListener("click", self._proxies[-1])
        confirm_overlay = get_el("wb-confirm-overlay")
        if confirm_overlay is not None:
            self._proxies.append(create_proxy(self._on_confirm_click))
            confirm_overlay.addEventListener("click", self._proxies[-1])

        # WB-036: the add-object controls and the needs-placement tray are
        # RETIRED — the drawio pane is the single plan-edit surface; objects
        # are added by drawing there (unassigned markers -> catalog apply).

        # Amendment A R-A5: the Advanced toggle lived in the detail-pane
        # header — RETIRED with the plan-screen editors (WB-035 R-5.1
        # amendment: the drawio pane is the single edit surface).

        # WB-029 R-12: mount the theme picker; swatches apply + remember.
        slot = get_el("wb-theme-slot")
        if slot is not None:
            slot.innerHTML = picker_html()
            for el in js.document.querySelectorAll(".wb-swatch"):
                self._proxies.append(create_proxy(
                    lambda *_, t=str(el.getAttribute("data-theme")):
                    apply_theme(self, t, remember=True)
                ))
                el.addEventListener("click", self._proxies[-1])
            apply_theme(self, current_theme())  # marks the active swatch

        # WB-031 R-2: Accept (plan -> confirm) + Build (confirm -> builder).
        # (User feedback 2026-11-22: the plan-screen button is "Accept" —
        # accept the current scene and advance. The per-object editor keeps
        # its own Apply under a UNIQUE id: the old duplicate wb-apply id made
        # get_el bind the editor handler to the plan-header button.)
        accept_btn = get_el("wb-accept")
        if accept_btn is not None:
            self._proxies.append(create_proxy(
                lambda *_: spawn(self._on_apply(), "apply")))
            accept_btn.addEventListener("click", self._proxies[-1])
        build_btn = get_el("wb-build")
        if build_btn is not None:
            self._proxies.append(create_proxy(
                lambda *_: spawn(self._send_to_builder(), "build")))
            build_btn.addEventListener("click", self._proxies[-1])
        # WB-039 R-9.1: the Confirm stage's Map button — independent of the
        # 3D Scene path (R-1.3): each disables only while its own job runs.
        map_btn = get_el("wb-build-map")
        if map_btn is not None:
            self._proxies.append(create_proxy(
                lambda *_: spawn(self._generate_map(), "map")))
            map_btn.addEventListener("click", self._proxies[-1])

        # WB-035 R-2.2: drawio pane postMessage bridge — the embed sends
        # {event:"init"} when ready (we answer with our scene XML) and
        # {event:"save"|"autosave"|"exit"} with edited XML (we apply it).
        self._proxies.append(create_proxy(self._on_drawio_message))
        js.window.addEventListener("message", self._proxies[-1])

        # WB-026 canvas events + rotate buttons — RETIRED with the plan
        # canvas (WB-035 R-2.3): the drawio pane owns plan interaction now.
        # The drag/rotate methods stay defined but unwired until the pane
        # flow needs them again; wiring them to removed elements is the
        # browser-entrypoint crash class (spec-wb-031 c282187 lesson).

        # WB-031 R-1: hash routing + per-screen enter hooks.
        self._proxies.append(create_proxy(self._on_hashchange))
        js.window.addEventListener("hashchange", self._proxies[-1])
        first = (js.location.hash or "#/create").lstrip("#/") or "create"
        if first.startswith("restore/"):
            # the cross-app deep link (wb-scenario-addon): a Mythwarden
            # "View in World Builder" opens this and we restore straight
            # into the scene
            self.go("history")
            spawn(self._restore_history(first.split("/", 1)[1]), "restore")
        else:
            self.go(first)

        # A-3: continuous health poll — first check immediately, then 5 s.
        spawn(self._health_loop(), "health")

        # WB-035 R-2 (pane prerequisite): the staging scene used to live only
        # in browser memory, so a page reload orphaned it — the plan pane
        # came up empty even though the server still held the last generated
        # scene (caught live by the owner, 2026-12-03). Hydrate on startup.
        spawn(self._restore_last(), "restore-last")

    async def _restore_last(self) -> None:
        """Adopt the server's last generated scene as the staging scene
        (same adoption path as a History restore, minus the navigation)."""
        from pyodide.http import pyfetch

        try:
            resp = await pyfetch("/api/scene/last")
            data = await resp.json()
        except Exception:  # noqa: BLE001 — offline startup: health reports it
            return
        if not resp.ok or data.get("ok") is not True or not data.get("scene"):
            return  # nothing generated yet
        if self._scene:
            return  # a restore/generation already ran — never clobber it
        self._scene = data["scene"]
        self._needs_placement = list(data.get("needs_placement") or [])
        self._current_history_id = data.get("history_id")
        self._render_scene({
            "scene": self._scene,
            "resolved": data.get("resolved") or {},
            "catalog_notes": data.get("catalog_notes") or [],
            "project_title": data.get("project_title") or "",
        })
        self._project_title = str(data.get("project_title") or "")
        self._flash(
            f"Restored {self._scene.get('name', 'the last scene')} from the "
            "server — it is on the Scene and Plan screens.", ok=True)

    def _mount_theme_picker(self, *_args) -> bool:
        """WB-031 amendment: mount the theme picker at the far right of the
        header toolbar row. Returns False (and retries later, via the
        setTimeout chain in load_ui) while the toolbar's JS widget has not
        mounted its host yet — a missed querySelector comes back as JsNull,
        never None (the WB-026 crash class). NB: the toolbar host IS the
        header cell's container (div.wapyt-cell-body.wapyt-toolbar), so
        querySelector on the cell never matches it — query the document.
        Idempotent: a second call sees the picker already in place."""

        def _real(el) -> bool:
            return el is not None and type(el).__name__ != "JsNull"

        host = js.document.querySelector(".wapyt-toolbar")
        if not _real(host):
            return False
        if _real(host.querySelector(".wb-themes")):
            return True  # already mounted
        picker = js.document.createElement("div")
        picker.innerHTML = picker_html()
        themes_el = picker.firstElementChild
        themes_el.style.marginLeft = "auto"
        themes_el.style.flex = "0 0 auto"
        host.appendChild(themes_el)
        if not getattr(self, "_theme_click_wired", False):
            self._theme_click_wired = True
            self._proxies.append(create_proxy(self._on_swatch))
            host.addEventListener("click", self._proxies[-1])
        apply_theme(self, current_theme())
        return True

    def _on_swatch(self, ev) -> None:
        sw = closest(ev, ".wb-swatch")
        if sw:
            apply_theme(self, attr(sw, "data-theme"), remember=True)

    def go(self, screen_id: str) -> None:
        """WB-031 R-2: switch the main-panel screen (hash-routed)."""
        if screen_id not in self.SCREENS:
            screen_id = "create"
        if self.screen_id == screen_id:
            return
        for sid in self.SCREENS:
            el = get_el(f"wb-screen-{sid}")
            if el is not None:
                el.style.display = "block" if sid == screen_id else "none"
        if self.sidebar.get_active() != screen_id:
            self.sidebar.set_active(screen_id)
        self.screen_id = screen_id
        if js.location.hash != f"#/{screen_id}":
            js.location.hash = f"#/{screen_id}"
        if screen_id == "create":
            spawn(self._creator_open(), "creator-open")
        elif screen_id == "plan":
            spawn(self._load_plan_pane(), "plan-pane")
            self._render_needs_tray()
        elif screen_id == "confirm":
            self._render_confirm()
            spawn(self._load_confirm_png(), "confirm-png")
        elif screen_id == "history":
            spawn(self._render_history(), "history")
            spawn(self._load_files_tree(), "files")

    def _on_hashchange(self, *_e) -> None:
        target = (js.location.hash or "").lstrip("#/") or "create"
        if target != self.screen_id:
            self.go(target)

    def _on_interpretation(self, *_) -> None:
        """WB-036 R-7: Loose (default) reports extras; Strict
        repair-feeds them. Travels with the generation call, not the
        scene schema."""
        self._interpretation = str(
            js.document.getElementById('wb-interpretation').value or 'loose')

    def _on_title_input(self, *_) -> None:
        """WB-035: the Title becomes the project folder name under
        ~/jotunheimPress/world-builder/ (slug + date stamp at first save)."""
        self._project_title = str(
            js.document.getElementById("wb-title").value or "").strip()

    def _on_advanced_toggle(self, *_) -> None:
        """RETIRED (WB-035 R-5.1 amendment): the Advanced JSON editor and the
        plan-screen object editor are gone — the drawio pane is the single
        edit surface for the plan. Non-spatial object editing moves to the
        Associations-step design (R-6)."""
        return

    def _on_toolbar(self, p) -> None:
        item = (p or {}).get("id")
        if item == "ping":
            spawn(self._check_health(report=True), "ping")
        elif item == "to-builder":
            spawn(self._send_to_builder(), "to-builder")
        elif item == "diag":
            self._diag()

    # ---- Amendment A helpers (R-A1/R-A2/R-A4) ----------------------------

    def _diag(self, *_) -> None:
        """WB-026 debugging aid: DOM + plan render self-check. The result
        line is shown in the status banner, a message popup, and the
        console — paste it back if the plan view misbehaves."""
        results = []
        for el_id in (
            "wb-plan-box", "wb-plan-pane", "wb-drawio-frame", "wb-objects",
            "wb-plan-pane", "wb-drawio-frame", "wb-objects", "wb-detail",
            "wb-status",
        ):
            el = get_el(el_id)
            results.append(f"{el_id}: {'ok' if el is not None else 'MISSING'}")
        results.append(f"plan module: {'ok' if self.plan is not None else 'None'}")
        results.append(f"scene: {'set' if self._scene else 'empty'}")
        results.append(f"resolved: {len(self._resolved)} entries")
        results.append(
            f"drawio xml: {'loaded' if self._drawio_xml else 'empty'} "
            f"(pane init: {self._drawio_ready})")
        msg = "DIAG | " + " | ".join(results)
        js.console.info(msg)
        toast(msg)
        self._flash(msg, ok=None)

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
        if ok and not getattr(self, "_brand_versioned", False):
            # WB-release hygiene (owner finding: the brand still said
            # "v026.2"): the version comes from the VERSION file via
            # /api/health, applied once on the first good poll
            version = str(data.get("version") or "")
            if version:
                self._brand_versioned = True
                self.toolbar.set_text("brand",
                                      "World Builder " + version)
                js.document.title = "World Builder " + version
        self.toolbar.set_text(
            "status",
            ("backend: kobold up" if kobold_ok else "backend: kobold DOWN")
            if ok else "backend: unreachable",
        )
        self._render_banner(ok, kobold_ok)
        if report:
            toast(json.dumps(data) if ok else f"ping failed: {data}")
        elif was_kobold_ok is False and kobold_ok:
            toast("KoboldCPP is back — Generate re-enabled (no reload needed).")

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
                f"⚠ World Builder backend unreachable at {js.location.host} — "
                "start it with <code>python service.py</code>. "
                "This banner clears itself when it returns.</div>"
            )

    # ---- generation flow (spec §4) -------------------------------------

    async def _generate(self, prompt: str = "",
                        project_title: str = ""):
        if self._backend_ok is False:
            toast("KoboldCPP is down — Generate is disabled. It will "
                    "re-enable automatically when the backend returns.")
            return
        prompt = (prompt or "").strip()
        if not prompt:
            toast("No scene prompt to generate from — finish the guided "
                  "interview first.")
            return
        seed_raw = js.document.getElementById("wb-seed").value
        seed = int(seed_raw) if seed_raw else None
        # WB-039 R-2.1: the generation prompt is the battlemap prompt's
        # verbatim seed; remembered for the Confirm stage's Map button.
        self._generation_prompt = prompt

        self._busy = True  # R-A3: selection locked until reveal completes
        self._set_gen("Generating... (local LLM, 30-120s)")
        detail_pre = js.document.getElementById("wb-detail")
        detail_pre.textContent = "generating…"
        # R-7c live pass: the Scene screen must never sit blank while the
        # pipeline works — the progress lives here, not just the toolbar
        self._gen_pct = 4
        status_el = js.document.getElementById("wb-status")
        if status_el is not None:
            status_el.innerHTML = (
                "<div style='font-size:14px;padding:12px;border:1px solid "
                "rgba(127,127,127,0.3);border-radius:6px'>"
                "<span class='wb-spin'>&#9881;</span> Generating your "
                "scene &mdash; this takes 30&ndash;120 seconds with the local "
                "LLM."
                "<div style='background:rgba(127,127,127,0.25);"
                "border-radius:4px;height:10px;margin:8px 0 4px'>"
                "<div id='wb-gen-bar' style='background:#2e7d32;height:10px;"
                "border-radius:4px;width:4%;transition:width .5s'></div>"
                "</div>"
                "Progress: <b id='wb-gen-live'>starting…</b></div>")
        data: dict | None = None
        try:
            # WB-029 slice 4 (R-16/R-17): streamed pass progress + heartbeat
            # ticks, terminal result/error event. Single action slot: _busy.
            async for ev in Generate().run(prompt, seed,
                                           self._interpretation,
                                           self._project_title):
                if not isinstance(ev, dict):
                    continue
                kind = ev.get("type")
                if kind == "progress":
                    message = f"{ev.get('message', '')}…"
                    low = message.lower()
                    for needle, floor in (
                        ("loading rules", 8), ("intent call running", 15),
                        ("intent parsed", 45), ("solver pass", 55),
                        ("building prompt", 10), ("one-shot llm call", 25),
                        ("repair attempt", 80), ("claim checks", 96),
                        ("scene validated", 93),
                    ):
                        if needle in low:
                            self._gen_pct = max(self._gen_pct, floor)
                            break
                    self._set_gen(message)
                    live = js.document.getElementById("wb-gen-live")
                    if live is not None:
                        live.textContent = message
                    bar = js.document.getElementById("wb-gen-bar")
                    if bar is not None:
                        bar.style.width = f"{self._gen_pct}%"
                elif kind == "tick":
                    self._gen_pct = min(self._gen_pct + 1, 90)
                    self._set_gen(
                        f"Generating... ({ev.get('elapsed', 0):.0f}s, local LLM)"
                    )
                    bar = js.document.getElementById("wb-gen-bar")
                    if bar is not None:
                        bar.style.width = f"{self._gen_pct}%"
                elif kind == "error":
                    self._busy = False
                    self._set_gen("Generate failed")
                    self._schedule_ready()
                    self._flash(f"generate failed: {ev.get('error')}", ok=False)
                    detail_pre.textContent = str(ev.get("error"))
                    js.console.error(f"generate: {ev!r}")
                    toast("generate failed: see details")
                    return
                elif kind == "result":
                    data = ev
        except Exception as e:  # noqa: BLE001 — transport failures surface in UI
            self._busy = False
            self._set_gen("Generate failed")
            self._schedule_ready()
            self._flash(f"generate failed: {e}", ok=False)
            js.console.error(f"generate: {e!r}")
            toast(f"generate failed: {e}")
            return

        if data is None or data.get("ok") is not True:
            self._busy = False
            self._set_gen("Generate failed")
            self._schedule_ready()
            err = (data or {}).get("error", "stream ended without a result")
            self._flash(f"generate failed: {err}", ok=False)
            detail_pre.textContent = str(err)
            toast("generate failed: see details")
            return

        # R-7c: the bar earned its 100% — show it for a beat before the
        # reveal whisks the user to the plan
        self._gen_pct = 100
        bar = js.document.getElementById("wb-gen-bar")
        if bar is not None:
            bar.style.width = "100%"
        live = js.document.getElementById("wb-gen-live")
        if live is not None:
            live.textContent = "complete"
        await asyncio.sleep(0.7)

        self._busy = False  # R-A3: unlock selection once the scene lands
        self._resolved = data.get("resolved") or {}  # WB-026 R-1
        self._needs_placement = list(data.get("needs_placement") or [])
        # WB-031 R-3: remember which history entry this generation recorded,
        # so Build can mark the row with where the builder wrote the scene.
        if data.get("history_id"):
            self._current_history_id = data["history_id"]
        self._set_gen("Scene generation complete")
        self._schedule_ready()
        # WB-030 R-4.2 (amended 2026-11-22): auto second opinions are ALWAYS
        # on — never delays the reveal; an identical prompt skips the repeat
        # opinion (same scene, no new opinion needed).
        auto_id = f"{prompt}|{seed}"
        if auto_id != self._last_auto_id:
            self._last_auto_id = auto_id
            spawn(self._second_opinion(auto=True), "auto-2nd-opinion")
        try:
            self._render_scene(data)
            self.go("plan")  # WB-031 R-2: straight into the plan on completion
            notes = ((data.get("catalog_notes") or [])
                     + (data.get("claim_notes") or []))
            # notes carry their own pass prefix ("catalog: ", "rules: ") —
            # strip them here so the flash doesn't read "catalog: catalog: ..."
            cleaned = [
                (n[9:] if n.startswith("catalog: ")
                 else n[7:] if n.startswith("rules: ") else n)
                for n in notes[:3]
            ]
            self._flash(
                "Scene generation complete"
                + (" · notes: " + "; ".join(cleaned) if cleaned else ""),
                ok=True,
            )
        except Exception as e:  # noqa: BLE001 — post-processing must be visible
            js.console.error(f"generate post-processing: {e!r}")
            self._flash(f"post-generation error: {e!r}", ok=False)

    # ---- WB-010 handoff (Step C) ----------------------------------------

    # WB-039 R-9.1/R-9.4: the Confirm stage's battlemap job.
    async def _generate_map(self) -> None:
        if not self._has_scene or not self._scene:
            toast("No scene to map — generate one first.")
            return
        btn = get_el("wb-build-map")
        notes_el = get_el("wb-map-notes")
        notes = str(notes_el.value or "") if notes_el is not None else ""
        # R-2.1: the generation prompt verbatim; a restored session falls
        # back to the scene's own description.
        prompt = getattr(self, "_generation_prompt", "") \
            or (self._scene.get("description") or "")
        if btn is not None:
            btn.disabled = True
        self._set_gen("Map: rendering battlemap…")
        try:
            async for ev in Map().generate(prompt, self._scene,
                                           self._project_title,
                                           self._creator_project or "",
                                           notes):
                if not isinstance(ev, dict):
                    continue
                kind = ev.get("type")
                if kind == "tick":
                    self._set_gen(f"Map: rendering… {ev.get('elapsed', 0)}s")
                elif kind == "error":
                    self._flash(f"map failed: {ev.get('error')}", ok=False)
                    toast(f"map failed: {ev.get('error')}")
                elif kind == "result":
                    rel = ev.get("path", "")
                    self._set_gen(f"Map done: {rel}")
                    self._flash(f"Battlemap saved: {rel} (labeled twin "
                                f"{ev.get('labeled_path', '')})", ok=True)
                    # the labeled twin shows on Confirm — the review surface
                    self._show_map_result(ev.get("labeled_url")
                                          or ev.get("url") or "")
        except Exception as e:  # noqa: BLE001 — transport failures surface
            self._flash(f"map failed: {e}", ok=False)
            toast(f"map failed: {e}")
        finally:
            if btn is not None:
                btn.disabled = False
            self._set_gen("Ready (local LLM, 30-60s)")

    def _show_map_result(self, url: str) -> None:
        """R-6.2: the finished battlemap shows on the Confirm page."""
        img = get_el("wb-confirm-battlemap")
        if img is not None and url:
            img.src = url
            img.style.display = "block"

    async def _send_to_builder(self):
        from pyodide.http import pyfetch

        if not self._has_scene:
            toast("No scene to send — generate one first.")
            return
        # WB-025 R-5: the EDITED staging scene is what builds — not _LAST.
        # WB-031 R-3: history_id rides along so the backend can mark_built
        # on the History row that produced this scene.
        body = json.dumps({
            "scene": self._scene,
            "history_id": self._current_history_id,
        }) if self._scene else "{}"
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
            toast(f"send to builder failed: {e}")
            return
        if not resp.ok or data.get("ok") is not True:
            js.console.error(f"to-builder: {data!r}")
            self._flash(
                f"send to builder failed: {data.get('error', resp.status)}",
                ok=False,
            )
            toast(f"send to builder failed: {data.get('error', resp.status)}")
            return
        self.toolbar.set_text("genstatus", f"sent: {data['file']} — waiting for build…")
        self._flash(f"Sent to builder: {data['file']} — waiting for build…", ok=None)
        # Poll the outbox for the matching scene-id; the watcher builds
        # asynchronously, so the .tscn path only becomes known here.
        # WB-036 fix: capture the newest outbox mtime BEFORE sending — the
        # poll then ignores STALE builds of the same scene name (the old
        # code reported a previous build as the new one).
        after_mtime = 0.0
        try:
            pre = await pyfetch("/api/scene/outbox")
            pre_ob = await pre.json()
            after_mtime = float(pre_ob.get("mtime") or 0.0)
        except Exception:  # noqa: BLE001 — poll without the filter
            after_mtime = 0.0
        slug = (
            re.sub(r"[^a-z0-9]+", "-", self._scene_name.lower()).strip("-") or "scene"
        )
        for _ in range(15):
            await asyncio.sleep(1.0)
            try:
                poll = await pyfetch(f"/api/scene/outbox?after_mtime={after_mtime}")
                ob = await poll.json()
            except Exception:  # noqa: BLE001 — transient; keep polling
                continue
            sid = ob.get("scene_id")
            if ob.get("ok") and sid and sid.startswith(slug + "-") and ob.get("tscn"):
                self.toolbar.set_text("genstatus", f"built: {sid}")
                self._flash(f"Build complete: {ob.get('dir')}/scene_001.tscn", ok=True)
                # WB-035: export the build into the user data root — the
                # project's godot/ folder (WB-010 template root) receives
                # scenes/<build-id>/; the drawio map was saved at Accept.
                try:
                    exp = await pyfetch(
                        "/api/project/export", method="POST",
                        headers={"Content-Type": "application/json"},
                        body=json.dumps({"dir": ob.get("scene_id")
                                         or ob.get("dir"),
                                         "project_title":
                                             self._project_title}),
                    )
                    expd = await exp.json()
                except Exception as e:  # noqa: BLE001 — transport surfaces
                    self._flash(f"project export failed: {e}", ok=False)
                    toast(f"project export failed: {e}")
                    self.go("history")
                    return
                if exp.ok and expd.get("ok"):
                    self._flash(
                        f"Build complete — exported to ~/jotunheimPress/"
                        f"world-builder/{expd.get('project_dir')}/godot/"
                        f"scenes/{ob.get('scene_id')}", ok=True)
                    toast(f"Scene exported to ~/jotunheimPress/world-builder/"
                          f"{expd.get('project_dir')}/godot/")
                else:
                    self._flash("project export: "
                                + str(expd.get("error", "unknown")), ok=False)
                    toast("project export: "
                          + str(expd.get("error", "unknown")))
                self.go("history")  # WB-031 R-2: the flow lands on History
                return
        self.toolbar.set_text("genstatus", "sent (no .tscn within 15 s)")
        self._flash("Scene sent, but no .tscn within 15 s — check the watcher "
                    "and data/scenes_failed/", ok=False)
        toast(
            "Scene sent to the inbox, but the builder produced no .tscn "
            "within 15 s — check that `python -m godot_builder watch` is "
            "running and data/scenes_failed/ for rejects."
        )

    async def _second_opinion(self, auto: bool = False):
        """WB-029 slice 5: Fortuna typed-decision second opinions (R-20).

        Posts the staging scene; Fortuna answers yes/no + score questions
        about the scene FACTS in under a second on a small model. Graceful
        absence: a skip message when Fortuna is down, never a failure."""
        from pyodide.http import pyfetch

        if not self._has_scene:
            if not auto:
                toast("No scene to review — generate one first.")
            return
        if not auto:
            self._flash("asking Fortuna…", ok=None)
        try:
            resp = await pyfetch(
                "/api/scene/second-opinion", method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"scene": self._scene}),
            )
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — spike degrades, never fails
            self._flash(f"second opinion failed: {e}", ok=False)
            return
        if not data.get("ok"):
            if not auto:
                self._flash(str(data.get("reason") or data.get("error") or "skipped"),
                            ok=None)
            return
        lines = []
        for op in data.get("opinions") or []:
            verdict = op.get("answer")
            if verdict is None:
                lines.append(f"{op['id']}: no answer")
            elif isinstance(verdict, (int, float)):
                lines.append(f"{op['id']}: {verdict:.2f}")
            else:
                mark = " !" if op.get("actionable") else ""
                lines.append(f"{op['id']}: {verdict}{mark}")
        self._flash("Fortuna: " + " · ".join(lines) if lines else
                    "Fortuna: no applicable questions for this scene", ok=True)

    def _render_scene(self, result: dict) -> None:
        self._has_scene = True
        scene = result["scene"]
        # WB-030 fix: a new generation replaces the staging scene — stale
        # selection/drag state points at ids that no longer exist.
        self._selected = None
        self._drag = None
        self._ghost = None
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

        # WB-035: the Title field follows the payload's project title
        # (user-entered) or the generated scene name.
        want_title = result.get("project_title") or self._project_title \
            or scene.get("name", "")
        title_el = get_el("wb-title")
        if title_el is not None and want_title:
            title_el.value = want_title
            self._project_title = want_title

        rows = self._build_rows(objects)
        self._render_object_table(rows)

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
        # editor first, but never let it block the plan (WB-026: a thrown
        # _render_editor silently killed _render_plan for a whole session)
        # WB-035 R-5.1 amendment: the editor is retired — the drawio pane is
        # the single plan-edit surface.
        self._render_plan()  # WB-026: plan mirrors the staging state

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

    def _on_objects_click(self, ev) -> None:
        """WB-031: delegated row click on the plain-HTML object table."""
        tr = closest(ev, "tr[data-oid]")
        if tr:
            self._select_object(attr(tr, "data-oid"))

    def _render_object_table(self, rows: list[dict]) -> None:
        """WB-031 (user feedback): plain-HTML object table — replaced the
        wapyt DataTable whose on_select was unreliable inside a hidden
        screen container. Clicking a row fills the details pane."""
        host = get_el("wb-objects")
        if host is None:
            return
        if not rows:
            host.innerHTML = ("<div style='opacity:0.6;font-size:13px'>"
                              "No scene yet — describe one above and hit "
                              "Generate scene.</div>")
            return
        head = ("<tr style='text-align:left;opacity:0.7'>"
                "<th style='padding:3px 8px'>ID</th>"
                "<th style='padding:3px 8px'>Name</th>"
                "<th style='padding:3px 8px'>Kind</th>"
                "<th style='padding:3px 8px'>Primitive / Meshy prompt</th>"
                "<th style='padding:3px 8px'>Position (m)</th>"
                "<th style='padding:3px 8px'>Collision</th></tr>")
        trs = []
        for r in rows:
            sel = ("background:rgba(90,140,255,0.18);"
                   if r["id"] == self._selected else "")
            trs.append(
                f"<tr data-oid='{r['id']}' style='cursor:pointer;{sel}'>"
                f"<td style='padding:3px 8px'><code>{r['id']}</code></td>"
                f"<td style='padding:3px 8px'>{r['name']}</td>"
                f"<td style='padding:3px 8px'>{r['kind']}</td>"
                f"<td style='padding:3px 8px'>{r['detail']}</td>"
                f"<td style='padding:3px 8px;text-align:right'>{r['pos']}</td>"
                f"<td style='padding:3px 8px'>{r['collision']}</td></tr>")
        host.innerHTML = ("<table style='border-collapse:collapse;width:100%;"
                          "font-size:12px'>" + head + "".join(trs) + "</table>")

    def _select_object(self, oid: str | None) -> None:
        if self._busy:
            return  # R-A3: selection locked during generation/reveal
        if not oid or not getattr(self, "_objects", None):
            return
        obj = next((o for o in self._objects if o.get("id") == oid), None)
        if obj is not None:
            self._selected = oid  # WB-025: selection drives the editor
            # WB-035 R-5.1 amendment: READ-ONLY detail — layout edits happen
            # in the drawio pane; the per-object editor and JSON editor are
            # retired.
            self._render_object_table(
                self._build_rows(getattr(self, "_objects", [])))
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
        """RETIRED (WB-035 R-5.1 amendment): the per-object editor is gone —
        the drawio pane is the single plan-edit surface. Non-spatial object
        editing moves to the Associations-step design (R-6)."""
        return
    # ---- Amendment A R-A5: Advanced Toolset (raw JSON editing) ------------

    def _render_json_pane(self) -> None:
        """RETIRED (WB-035 R-5.1 amendment): the Advanced JSON editor is gone
        — the drawio pane is the single plan-edit surface; wb-detail is a
        read-only view."""
        return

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
        # JsNull guard (get_el pattern): wb-review-status lives on the plan
        # screen; the retired editor used to host it — a missing element
        # crashed the whole apply task (WB-035 live bug, 2026-12-04).
        if el is None or type(el).__name__ == "JsNull":
            return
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
            toast(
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
        """RETIRED (WB-036): the plan-header add-object control is gone —
        objects are added by drawing in the drawio pane."""
        return

    async def _review(self) -> bool:
        """POST the staging scene for validation + catalog application —
        the live "will build" state (spec R-5). Returns success (WB-031:
        Apply gates the Confirm screen on it)."""
        from pyodide.http import pyfetch

        if not self._scene:
            return False
        try:
            resp = await pyfetch(
                "/api/scene/review", method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"scene": self._scene,
                                 "project_title": self._project_title}),
            )
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — transport failures surface
            self._set_status(f"review failed: {e}", bad=True)
            self._flash(f"review failed: {e}", ok=False)
            return False
        if not resp.ok or data.get("ok") is not True:
            issues = data.get("issues") or [data.get("error", f"HTTP {resp.status}")]
            self._set_status("WILL NOT BUILD: " + "; ".join(issues[:4]), bad=True)
            self._flash(
                "WILL NOT BUILD: " + "; ".join(issues[:4]), ok=False,
            )
            return False
        self._scene = data["scene"]  # adopt the catalog-applied scene
        self._resolved = data.get("resolved") or {}  # WB-026 R-1
        self._render_scene({"scene": self._scene})
        # WB-035 R-2.3: the pane is the single plan-edit surface — any
        # out-of-pane scene change (add-object, future manifest edits)
        # reloads it so the pane never goes stale.
        if self.screen_id == "plan":
            spawn(self._load_plan_pane(), "plan-pane")
        notes = data.get("notes") or []
        summary = "will build ✓" + (f" · {'; '.join(notes[:3])}" if notes else "")
        self._set_status(summary)
        self._flash(summary, ok=True)
        return True

    async def _on_apply(self) -> None:
        """WB-031 R-2.3 (user feedback: the Apply button was wired to a
        method that was never defined — a silent no-op). WB-035: capture the
        pane's PNG export FIRST (the live pane holds the authoritative
        map), then run the review and persist map + scene into the user
        data root, then advance to Confirm. If the pane is not live (or the
        export stalls past the fallback timer), proceed without the PNG."""
        if not self._has_scene:
            toast("Nothing to apply — generate a scene first.")
            return
        frame = get_el("wb-drawio-frame")
        if frame is not None and self._drawio_ready:
            self._pending_save = True
            frame.contentWindow.postMessage(
                json.dumps({"action": "export", "format": "png"}), "*")
            fallback = js.setTimeout(
                create_proxy(self._accept_fallback_now), 6000)
            self._proxies.append(fallback)  # pin the timer callback
            return
        await self._finish_accept(None)

    def _accept_fallback_now(self, *_) -> None:
        """Export-stall fallback: proceed without the PNG (the map XML from
        the last autosave is still saved)."""
        if self._pending_save:
            spawn(self._finish_accept(None), "accept-finish")

    async def _finish_accept(self, png_datauri: str | None) -> None:
        self._pending_save = False
        self._flash("validating staging scene…", ok=None)
        try:
            ok = await self._review()
        except Exception as e:  # noqa: BLE001 — never a silent death again
            toast(f"accept failed: {e}")
            self._flash(f"accept failed: {e}", ok=False)
            return
        if not ok:
            toast("accept failed - the review pass rejected the scene "
                  "(see the notes)")
            return
        if await self._save_project(png_datauri):
            self.go("confirm")

    async def _save_project(self, png_datauri: str | None) -> bool:
        """POST the map (last-applied pane XML) + PNG into the user data
        root project folder (WB-035 user-root design)."""
        from pyodide.http import pyfetch

        try:
            resp = await pyfetch(
                "/api/plan/save", method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps({
                    "scene": self._scene,
                    "xml": self._last_pane_xml or self._drawio_xml,
                    "png": png_datauri,
                    "project_title": self._project_title,
                }),
            )
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — transport failures surface
            self._flash(f"map save failed: {e}", ok=False)
            toast(f"map save failed: {e}")
            return False
        if not resp.ok or data.get("ok") is not True:
            issues = data.get("issues") or [data.get("error",
                                                    f"HTTP {resp.status}")]
            self._flash("map save: " + "; ".join(issues[:4]), ok=False)
            toast("map save: " + "; ".join(issues[:4]))
            return False
        self._flash(
            f"map saved to ~/jotunheimPress/world-builder/"
            f"{data.get('project_dir')}/{data.get('file')}", ok=True)
        return True

    # ---- WB-031: screens (needs tray, confirm, history) -------------------

    def _render_needs_tray(self) -> None:
        """RETIRED (WB-036): the needs-placement tray is gone — the drawio
        pane is the single plan-edit surface. Deferred objects surface via
        solver warnings and the needs-placement payload field."""
        return
        rows = []
        for i, entry in enumerate(self._needs_placement):
            n = entry.get("count", 0)
            if n <= 0:
                continue
            rows.append(
                f"<div style='display:flex;gap:8px;align-items:center;"
                f"padding:4px 0;font-size:13px'>"
                f"<span><b>{entry.get('type')}</b> × {n}</span>"
                f"<span style='opacity:0.6'>{entry.get('reason', '')}</span>"
                f"<span style='flex:1'></span>"
                f"<button data-np-idx='{i}' class='wb-np-add'>Add to plan</button>"
                f"</div>"
            )
        tray.innerHTML = (
            "<div style='border:1px solid rgba(230,170,0,0.5);border-radius:6px;"
            "padding:8px;margin:6px 0'>"
            "<div style='font-size:13px'><b>Needs placement</b> — the resolver "
            "could not place these. Add each one, then drag it into position."
            "</div>" + "".join(rows) + "</div>"
        ) if rows else ""

    def _on_needs_tray_click(self, ev) -> None:
        btn = closest(ev, ".wb-np-add")
        if not btn:
            return
        idx = attr(btn, "data-np-idx")
        try:
            i = int(idx)
        except (TypeError, ValueError):
            return
        if 0 <= i < len(self._needs_placement):
            spawn(self._add_needs_object(i), "add-needs-placement")

    def _add_needs_object(self, entry_idx: int) -> None:
        """R-2.2: drop one deferred object at a default spot; the review pass
        then positions/validates it and it joins the plan for dragging.

        Uses the /api/catalog type data (self._catalog, fetched at load) —
        wb.py is browser code and must not import engine modules (the
        appcode archive only carries appcode-local packages)."""
        entry = self._needs_placement[entry_idx]
        t = entry.get("type")
        rec = (self._catalog or {}).get(t)
        if rec is None or not self._scene:
            self._flash(f"cannot add '{t}': type data not loaded", ok=False)
            return
        room = (self._scene.get("rooms") or [{}])[0]
        size = room.get("size") or {}
        sx, sz = size.get("x", 8.0), size.get("z", 8.0)
        count = int(entry.get("count", 1))
        scale = rec.get("default_scale") or [1.0, 1.0, 1.0]
        mount = rec.get("default_mount") or ["floor", "on", 0.0]
        anchor = mount[0] if isinstance(mount, list) else "floor"
        # face-direction map: where each named wall sits on the room axes
        face = {"wall_north": (0.0, -1.0), "wall_south": (0.0, 1.0),
                "wall_east": (1.0, 0.0), "wall_west": (-1.0, 0.0)}.get(
            anchor, (0.0, 0.0))
        obj = {
            "id": f"{t}_manual_{count}",
            "name": f"{t.title()} (manual {count})",
            "kind": "primitive", "primitive": "CubeMesh",
            "position": {"x": face[0] * sx / 2, "y": 0.0, "z": face[1] * sz / 2},
            "rotation_deg": {"x": 0, "y": 0, "z": 0},
            "scale": {"x": scale[0], "y": scale[1], "z": scale[2]},
            "collision": rec.get("collision", "box"),
        }
        if anchor.startswith("wall"):
            obj["mount"] = {"anchor": anchor, "relation": mount[1],
                            "offset_along": 0.0, "height": mount[2]}
        else:
            obj["mount"] = {"anchor": "floor", "relation": "on",
                            "offset_along": 0.0, "height": 0.0}
        entry["count"] = max(0, count - 1)
        if entry["count"] <= 0:
            self._needs_placement.pop(entry_idx)
        room.setdefault("objects", []).append(obj)
        self._render_needs_tray()
        spawn(self._review(), "review")  # re-resolves; the plan re-renders

    # ---- WB-031: confirm + history screens --------------------------------

    def _render_confirm(self) -> None:
        """WB-031 R-2.3: static plan + read-only object table."""
        if not self._scene:
            return
        room = (self._scene.get("rooms") or [{}])[0]
        size = room.get("size") or {}
        entries = self._plan_entries()
        # PlanView.render wants FLAT lights/spawn ({x, z, ...}) — the raw
        # scene dicts nest position (KeyError('x'), live-caught 2026-12-04;
        # the old _render_plan flattened these, the confirm path never did).
        lights = [
            {"x": (lt.get("position") or {}).get("x", 0.0),
             "z": (lt.get("position") or {}).get("z", 0.0),
             "color": lt.get("color") or "#ffddaa"}
            for lt in room.get("lights") or []
        ]
        sp_all = self._scene.get("player_spawn") or {}
        sp = sp_all.get("position") or {}
        spawn_marker = {
            "x": sp.get("x", 0.0),
            "z": sp.get("z", 0.0),
            "facing": sp_all.get("facing_deg", 0.0),
        }
        self.confirm_view.render(
            [size.get("x", 8.0), size.get("y", 3.0), size.get("z", 8.0)],
            entries, lights, spawn_marker)
        host = get_el("wb-confirm-table")
        if host is None:
            return
        rows = []
        for o in room.get("objects") or []:
            pos = o.get("position") or {}
            rows.append(
                f"<tr><td style='padding:3px 8px'>{o.get('id', '')}</td>"
                f"<td style='padding:3px 8px'>{o.get('type', '')}</td>"
                f"<td style='padding:3px 8px'>{pos.get('x', 0):.2f}, "
                f"{pos.get('z', 0):.2f}</td></tr>"
            )
        host.innerHTML = (
            "<table style='width:100%;font-size:12px;border-collapse:collapse'>"
            "<tr style='text-align:left;opacity:0.7'><th style='padding:3px 8px'>ID"
            "</th><th style='padding:3px 8px'>Type</th>"
            "<th style='padding:3px 8px'>Position (x, z)</th></tr>"
            + "".join(rows) + "</table>"
        )

    async def _render_history(self) -> None:
        """WB-031 R-2.4 + WB-041 R-2a: past scenes newest-first, the
        newest row of each project carrying its collapsible file tree."""
        from pyodide.http import pyfetch

        host = get_el("wb-history-list")
        if host is None:
            return
        try:
            resp = await pyfetch("/api/scene/history")
            data = await resp.json()
        except Exception as e:  # noqa: BLE001
            host.innerHTML = f"<div style='opacity:0.6'>history unavailable: {e}</div>"
            return
        items = data.get("items") or []
        if not items:
            host.innerHTML = ("<div style='opacity:0.6'>No scenes yet — "
                              "generate one.</div>")
            return
        tree = await self._load_files_tree()
        projects = tree.get("projects") or [] if tree.get("ok") else []

        def build_names(p):
            names = []
            for c in p.get("items") or []:
                if c.get("kind") == "group" and c["id"].endswith("/build"):
                    names += [i.get("label") for i in c.get("items") or []]
            return names

        claimed = set()
        # WB-041 phase 2 (R-P2.4/R-P2.5): the Unclaimed block - orphan
        # project folders (adopt or delete) and outbox builds the watcher
        # never exported (import)
        unc = await Files().unclaimed()
        # WB-041 phase 2 (owner redesign): builds a scene can claim render
        # INSIDE that scene's own tree section; the top block is Orphaned -
        # only things with no scene connection at all
        self._files_unclaimed_by_project = unc.get("by_project") or {}
        block = ""
        orphan_folders = unc.get("orphan_folders") or []
        orphan_builds = unc.get("orphan_builds") or []
        if unc.get("ok") and (orphan_folders or orphan_builds):
            bits = []
            for f in orphan_folders:
                bits.append(
                    "<div style='padding:2px 0;font-size:12px'>"
                    "<span class='mdi mdi-folder-question-outline' "
                    "style='opacity:0.7'></span> "
                    + _esc(f.get("label") or f.get("id"))
                    + f" <span style='opacity:0.55'>({f.get('count')} files)</span> "
                    + "<button data-f-act='adopt' data-f-folder='"
                    + _esc(f.get("id")) + "' style='padding:2px 10px'>"
                    "Adopt</button> "
                    "<button data-f-act='delfolder' data-f-folder='"
                    + _esc(f.get("id"))
                    + "' style='padding:2px 10px;color:#ff8a80'>"
                    "Delete folder</button></div>")
            builds = sorted(unc.get("builds") or [],
                            key=lambda b: b.get("mtime") or 0, reverse=True)
            for b in orphan_builds[:5]:
                note = (" — " + b.get("note") if b.get("note") else "")
                bits.append(
                    "<div style='padding:2px 0;font-size:12px'>"
                    "<span class='mdi mdi-cube-outline' "
                    "style='opacity:0.7'></span> "
                    + _esc(b.get("id")) + note
                    + " <button data-f-act='discardbuild' data-f-path='"
                    + _esc(b.get("id"))
                    + "' style='padding:2px 10px;color:#ff8a80'>"
                    "Discard</button></div>")
            if len(orphan_builds) > 5:
                bits.append(
                    "<div style='padding:2px 0;font-size:12px;opacity:0.7'>"
                    "…and " + str(len(orphan_builds) - 5)
                    + " older ones</div>")
            if orphan_builds:
                bits.append(
                    "<div style='padding:4px 0 0 0'><button "
                    "data-f-act='discardbuilds' style='padding:2px 10px;"
                    "color:#ff8a80'>Discard all " + str(len(orphan_builds))
                    + " orphaned builds</button></div>")
            block = ("<div style='border:1px solid "
                     "rgba(127,127,127,0.3);border-radius:6px;"
                     "padding:6px 10px;margin:6px 0'>"
                     "<b style='font-size:12px'>Orphaned</b> - files on "
                     "disk with no scene: adopt them to bring them into "
                     "the History page, or delete them." + "".join(bits)
                     + "</div>")
        rows = []
        for item in items:
            hid = item.get("id", "")
            built = item.get("built") or ""
            built_bit = (f" · built <code>{built}</code>" if built else "")
            ptitle = item.get("project_title") or ""
            name = item.get("name", "")
            built_name = built.rsplit("/", 1)[-1].split(".")[0] if built \
                else ""
            # WB-041 phase 2 (R-P2.2): the Delete confirm tells the truth —
            # how many rows share this project folder and how many files it
            # holds, so "the folder goes with the last row" is predictable.
            pdir = item.get("project_dir") or ""
            shared = sum(1 for it2 in items
                         if (it2.get("project_dir") or "") == pdir) if pdir else 0
            pfiles = 0
            if pdir:
                pfiles = next((int(p.get("count") or 0) for p in projects
                               if p.get("id") == pdir), 0)
            proj = None
            if pdir:
                # WB-042: the record KNOWS its project folder (the API job
                # patches it; the page's flow sets it at plan_save) — exact
                # match beats the built-name and title heuristics.
                proj = next((p for p in projects if p.get("id") == pdir), None)
            if proj is None and built_name:
                proj = next((p for p in projects
                             if built_name in build_names(p)), None)
            if proj is None and ptitle:
                key = self._files_norm(ptitle)
                proj = next((p for p in projects
                             if self._files_norm(p.get("title") or "")
                             == key), None)
            folder = ""
            collapsible = ""
            title_html = "<b>" + _esc(ptitle or name) + "</b>"
            if proj is not None and proj["id"] not in claimed:
                claimed.add(proj["id"])
                folder = proj["id"]
                collapsible = self._files_row_tree_html(proj)
                title_html = ("<b style='cursor:pointer' data-f-act='toggle'"
                              " data-f-folder='" + _esc(proj["id"])
                              + "'>&#9656; " + _esc(ptitle or name) + "</b>")
            rows.append(
                f"<div style='padding:6px 0;"
                f"border-bottom:1px solid rgba(127,127,127,0.2)'>"
                f"<div style='display:flex;gap:10px;align-items:center'>"
                f"<div>{title_html}"
                f"<div style='opacity:0.6;font-size:12px'>"
                f"{item.get('timestamp', '')}"
                f" · {item.get('prompt', '')[:80]}{built_bit}</div></div>"
                f"<span style='flex:1'></span>"
                f"<button data-h-id='{hid}' class='wb-history-restore'>Restore"
                f"</button>"
                f"<button data-h-id='{hid}' class='wb-history-delete'"
                f" data-h-folder='{_esc(folder)}' data-h-built='{_esc(built_name)}'"
                f" data-h-pdir='{_esc(pdir)}' data-h-shared='{shared}'"
                f" data-h-files='{pfiles}'>Delete</button></div>{collapsible}</div>"
            )
        host.innerHTML = block + (
            "<div style='display:flex;gap:8px;align-items:center;"
            "font-size:12px;padding:4px 0'>"
            f"<span style='opacity:0.6'>{len(items)} scene"
            f"{'s' if len(items) != 1 else ''}</span>"
            "<span style='flex:1'></span>"
            "<button class='wb-history-clear'>Clear History Index</button></div>"
            + "".join(rows)
        )

    async def _restore_history(self, history_id: str) -> None:
        """R-2.4: stage a past scene and return to the Plan view."""
        from pyodide.http import pyfetch

        js.console.info("wb: restore coroutine started for", history_id)
        try:
            resp = await pyfetch(f"/api/scene/history/{history_id}")
            data = await resp.json()
            js.console.info("wb: restore fetch returned ok=", data.get("ok"))
        except Exception as e:  # noqa: BLE001
            self._flash(f"restore failed: {e}", ok=False)
            toast(f"restore failed: {e}")
            return
        if not data.get("ok"):
            self._flash(f"restore failed: {data.get('error', 'not found')}", ok=False)
            toast(f"restore failed: {data.get('error', 'not found')}")
            return
        self._render_scene({
            "scene": data.get("scene") or {},
            "resolved": data.get("resolved") or {},
            "catalog_notes": data.get("catalog_notes") or [],
            # WB-035: the restored payload carries the user's Title (the
            # project folder identity in the user data root)
            "project_title": data.get("project_title") or "",
        })
        self._project_title = str(data.get("project_title") or "")
        self._needs_placement = list(data.get("needs_placement") or [])
        self._current_history_id = history_id  # Build marks this row 'built'
        self._last_auto_id = None
        self.go("plan")
        self._flash(f"Restored {data.get('scene', {}).get('name', 'scene')} "
                    "— adjust in the plan view, then Apply.", ok=True)

    def _on_history_click(self, ev) -> None:
        """WB-031 R-3 (user feedback): delegated clicks on the history list —
        per-row Delete, Restore, and the Delete-all control."""
        fbtn = closest(ev, "[data-f-act]")
        if fbtn is not None:
            self._on_files_click(ev)
            return
        try:
            target = ev.target
            js.console.info(
                "wb: history click on", str(target.tagName),
                "classes:", str(target.className))
            btn = closest(ev, ".wb-history-delete")
            if btn is not None:
                hid = str(attr(btn, "data-h-id"))
                folder = str(attr(btn, "data-h-folder") or "")
                built = str(attr(btn, "data-h-built") or "")
                pdir = str(attr(btn, "data-h-pdir") or "")
                shared = int(str(attr(btn, "data-h-shared")) or "0")
                pfiles = int(str(attr(btn, "data-h-files")) or "0")
                if pdir and shared <= 1:
                    # WB-041 phase 2 (R-P2.2): the last scene of a project —
                    # the folder goes with it; say so before the confirm.
                    message = ("Delete this history record? It is the last "
                               "scene in its project: the project folder "
                               f"and its {pfiles} files go with it.")
                elif folder and built:
                    message = ("Delete this history record? The generation's "
                               "exported build is removed with it. Drawio "
                               "snapshots and other project files stay.")
                else:
                    message = "Delete this history record?"
                self._confirm_show(message, {"kind": "history",
                                             "hid": hid, "folder": folder,
                                             "built": built})
                return
            if closest(ev, ".wb-history-clear") is not None:
                spawn(self._clear_history(), "history clear")
                return
            btn = closest(ev, ".wb-history-restore")
            if btn is not None:
                hid = attr(btn, "data-h-id")
                js.console.info("wb: restoring history id", hid)
                spawn(self._restore_history(hid), "restore")
                return
            js.console.info("wb: history click matched no action")
        except Exception as e:  # noqa: BLE001 — handler errors must be VISIBLE
            js.console.error(f"wb: history click handler failed: {e!r}")
            toast(f"history click failed: {e}")

    async def _delete_history(self, history_id: str,
                              folder: str = "", built: str = "") -> None:
        """WB-031 R-3 + WB-041 R-2a + phase 2 R-P2.2: remove one history
        row. The server chains the whole project folder when this was the
        last row referencing it and no live interview lives there;
        otherwise the generation's exported godot build goes with the row
        (that build is unambiguously the generation's artifact; drawio
        snapshots are project-level and shared, so they stay)."""
        from pyodide.http import pyfetch

        # WB-035 live fix: an empty id produced DELETE /api/scene/history/
        # whose FastAPI 307 escalated to the delete-ALL route — the owner's
        # History was wiped this way (2026-12-03). Never fire it with an
        # empty id.
        if not history_id:
            self._flash("no history row selected — nothing deleted", ok=None)
            return

        try:
            resp = await pyfetch(
                f"/api/scene/history/{history_id}", method="DELETE")
            data = await resp.json()
        except Exception as e:  # noqa: BLE001
            self._flash(f"delete failed: {e}", ok=False)
            return
        if not data.get("ok"):
            self._flash(f"delete failed: {data.get('error', 'not found')}",
                        ok=False)
            return
        if self._current_history_id == history_id:
            # the staging scene's row is gone — Build no longer marks it
            self._current_history_id = None
        removed = ["history record"]
        if data.get("folder_removed"):
            # WB-041 phase 2 (R-P2.2): the server removed the whole project
            # folder (last row, no live interview) — everything is gone.
            removed.append(f"the project folder "
                           f"({data.get('files', 0)} files)")
        elif folder and built:
            out = await Files().delete(
                folder + "/godot/scenes/" + built)
            if out.get("ok"):
                removed += out.get("removed") or []
        text = "deleted: " + ", ".join(removed)
        if data.get("note"):
            text += " — " + data["note"]
        self._flash(text, ok=True)
        toast(text)
        await self._render_history()

    async def _clear_history(self) -> None:
        """WB-031 R-3: remove every history row, then refresh the screen."""
        from pyodide.http import pyfetch

        try:
            resp = await pyfetch("/api/scene/history", method="DELETE")
            data = await resp.json()
        except Exception as e:  # noqa: BLE001
            self._flash(f"clear failed: {e}", ok=False)
            return
        self._current_history_id = None
        self._flash(f"cleared {data.get('deleted', 0)} history rows", ok=True)
        await self._render_history()

    # ---- WB-026 plan view (spec R-2..R-5) ---------------------------------

    def _plan_entries(self) -> list[dict]:
        """Plan entries from the staging scene, preferring resolved
        transforms (spec R-2) and applying the in-flight drag ghost."""
        if not self._scene:
            return []
        room = self._scene["rooms"][0]
        entries = []
        for o in room.get("objects") or []:
            res = self._resolved.get(o.get("id")) or {}
            pos = res.get("position") or o.get("position") or {}
            yaw = res.get("yaw")
            if yaw is None:
                yaw = math.radians(
                    (o.get("rotation_deg") or {}).get("y", 0.0)
                )
            scale = o.get("scale") or {}
            entries.append({
                "id": o.get("id", ""),
                "x": pos.get("x", 0.0),
                "z": pos.get("z", 0.0),
                "yaw": yaw,
                # canonical convention: scale.x = width, scale.z = thickness
                "hw": max((scale.get("x") or 1.0) / 2.0, 0.15),
                "hd": max((scale.get("z") or 1.0) / 2.0, 0.15),
                "warnings": res.get("warnings") or [],
                "collision_none": o.get("collision") == "none",
                "selected": o.get("id") == self._selected,
                "ghost": self._drag is not None
                and self._drag.get("id") == o.get("id"),
                "mount": o.get("mount") or {},
            })
        if self._ghost:
            for entry in entries:
                if entry["id"] != self._ghost.get("id"):
                    continue
                anchor = entry["mount"].get("anchor", "")
                if anchor in ("wall_north", "wall_south"):
                    entry["x"] = self._ghost.get("offset_along", entry["x"])
                elif anchor in ("wall_east", "wall_west"):
                    entry["z"] = self._ghost.get("offset_along", entry["z"])
                else:
                    entry["x"] = self._ghost.get("x", entry["x"])
                    entry["z"] = self._ghost.get("z", entry["z"])
        return entries

    def _render_plan(self) -> None:
        """WB-026 legacy canvas render — RETIRED on the plan screen by the
        WB-035 drawio pane (R-2.3 / R-5.1). Kept only until the pane passes
        its live checks; the confirm screen's static canvas is separate."""
        return

    # ---- WB-035 drawio plan pane (R-2) --------------------------------------

    DRAWIO_EMBED_URL = ("/static/drawio/index.html?embed=1&proto=json"
                        "&spin=1&autosave=1")

    async def _load_plan_pane(self) -> None:
        """Fetch the resolved scene's .drawio XML (server-side R-1.9 render)
        and load it into a fresh pane iframe. A fresh iframe per load keeps
        the editor state in sync with the staging scene."""
        from pyodide.http import pyfetch

        pane = js.document.getElementById("wb-plan-pane")
        if pane is None:
            return
        if not self._scene:
            pane.innerHTML = ""
            self._flash("no scene to plan — generate first", ok=None)
            return
        try:
            resp = await pyfetch(
                "/api/plan/drawio", method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"scene": self._scene,
                                 "project_title": self._project_title}),
            )
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — transport failures surface
            self._flash(f"plan pane render failed: {e}", ok=False)
            toast(f"plan pane render failed: {e}")
            return
        if not resp.ok or data.get("ok") is not True:
            issues = data.get("issues") or [data.get("error",
                                                    f"HTTP {resp.status}")]
            self._flash("plan pane: " + "; ".join(issues[:4]), ok=False)
            toast("plan pane: " + "; ".join(issues[:4]))
            return
        self._drawio_xml = data["xml"]
        unassigned = data.get("unassigned") or []
        if unassigned:
            self._flash(
                f"{len(unassigned)} unclassified object(s) — they will be "
                "listed for rule assignment on Accept", ok=None)
        pane.innerHTML = (
            "<iframe id='wb-drawio-frame' style='width:100%;height:100%;"
            "border:0' src='" + self.DRAWIO_EMBED_URL + "'></iframe>"
        )
        # src is set in the markup above: an EMPTY src makes the iframe load
        # the app page itself (double Pyodide instance + GET / 302s in the
        # log — caught live, 2026-12-03).
        self._drawio_ready = False

    async def _files_snapshot(self, path: str) -> None:
        """WB-041 phase 2: render a map's drawio XML to a PNG twin via a
        hidden drawio embed (the same proto=json bridge the plan pane
        uses). For API-generated maps, which have no png twin - the
        pane's export only runs for page scenes."""
        import pyodide.ffi as _ffi  # noqa: F401 - create_proxy is bound below

        if getattr(self, "_files_snapshot_pending", None):
            self._flash("a snapshot is already rendering", ok=None)
            return
        out = await Files().read_map_xml(path)
        if not out.get("ok"):
            self._flash(out.get("error") or "could not read the map", ok=False)
            return
        old = get_el("wb-snapshot-frame")
        if old is not None:
            old.remove()
        host = js.document.createElement("div")
        host.id = "wb-snapshot-host"
        host.style.cssText = ("position:fixed;left:-10000px;top:0;"
                              "width:1024px;height:768px;overflow:hidden")
        iframe = js.document.createElement("iframe")
        iframe.id = "wb-snapshot-frame"
        iframe.style.cssText = "width:1024px;height:768px;border:0"
        iframe.src = self.DRAWIO_EMBED_URL
        host.appendChild(iframe)
        js.document.body.appendChild(host)
        self._files_snapshot_pending = {"path": path, "xml": out["text"],
                                        "tries": 0}
        self._flash("rendering the png snapshot…", ok=None)
        # a dropped frame must not strand the pending state
        self._files_snapshot_timer = js.setTimeout(
            create_proxy(self._snapshot_timeout), 12000)
        self._proxies.append(self._files_snapshot_timer)

    def _on_snapshot_message(self, msg: dict) -> None:
        """The hidden snapshot frame's side of the drawio protocol: init
        answers with the map XML, then the export request; the export
        response lands here and is saved as the png twin."""
        pending = getattr(self, "_files_snapshot_pending", None)
        if not pending:
            return
        frame = get_el("wb-snapshot-frame")
        if frame is None:
            return
        event = msg.get("event") or msg.get("action")
        if event == "init":
            frame.contentWindow.postMessage(
                json.dumps({"action": "load", "autosave": 1,
                            "xml": pending["xml"]}), "*")
            # give the graph a beat to lay out before asking for the png
            js.setTimeout(create_proxy(lambda *_: self._snapshot_export()),
                          1200)
        elif msg.get("event") == "export" or msg.get("action") == "export":
            data = msg.get("data")
            self._snapshot_cleanup()
            if not data:
                self._flash("the snapshot render came back empty", ok=False)
                return
            spawn(self._snapshot_save(pending["path"], str(data)),
                  "snapshot save")

    def _snapshot_export(self, *_):
        pending = getattr(self, "_files_snapshot_pending", None)
        if not pending:
            return
        frame = js.document.getElementById("wb-snapshot-frame")
        if frame:
            frame.contentWindow.postMessage(
                json.dumps({"action": "export", "format": "png"}), "*")

    def _snapshot_timeout(self, *_):
        """Export-stall fallback: the embed never answered - clean up and
        say so (the map XML is untouched)."""
        if getattr(self, "_files_snapshot_pending", None):
            self._snapshot_cleanup()
            self._flash("the snapshot render stalled - try again", ok=False)

    def _snapshot_cleanup(self) -> None:
        # WB-047 #45.4: clear THIS map's stall timer — a timer from a
        # previous map used to survive cleanup and kill the next one
        timer = getattr(self, "_files_snapshot_timer", None)
        if timer:
            js.clearTimeout(timer)
        self._files_snapshot_timer = None
        self._files_snapshot_pending = None
        host = get_el("wb-snapshot-host")
        if host is not None:
            host.remove()

    async def _snapshot_save(self, path: str, datauri: str) -> None:
        out = await Files().save_map_png(path, datauri)
        if out.get("ok"):
            self._flash("png snapshot saved: " + str(out.get("path") or ""),
                        ok=True)
            await self._render_history()
            # the slide this started from is now the image — if the overlay
            # is still open on it, show that instead of the placeholder
            overlay = get_el("wb-files-overlay")
            if overlay is not None and overlay.style.display == "block":
                self._files_show()
        else:
            self._flash(out.get("error") or "snapshot save failed", ok=False)

    def _on_drawio_message(self, event) -> None:
        """drawio embed protocol (proto=json): the frame posts
        {event:"init"} when ready — we answer with {action:"load", xml} —
        and {event:"save"|"autosave"|"exit"} carrying edited XML, which we
        push through /api/plan/apply (R-2.4). Foreign messages are ignored."""
        try:
            raw = event.data
            if not isinstance(raw, str):
                raw = str(raw)
            if not raw.startswith("{"):
                return
            msg = json.loads(raw)
        except Exception:  # noqa: BLE001 — foreign/odd messages are ignored
            return
        # WB-041 phase 2: the hidden snapshot frame (a map's PNG render)
        # answers here too — routed by source, never by pending-flag alone
        # (the live pane autosaves during a snapshot). get_el, not a raw
        # getElementById: a missing frame is JS null, and `is not None`
        # does not catch JsNull (the WB-026 bug class) — an unguarded
        # .contentWindow here killed the whole handler, so the drawio
        # frame's init was never answered and the pane sat on "Loading…"
        # (owner live pass 2026-12-12, both projects, every restore).
        snap = get_el("wb-snapshot-frame")
        if snap is not None:
            try:
                same_source = getattr(js.Object, "is")(event.source,
                                                       snap.contentWindow)
            except Exception:  # noqa: BLE001 — frame gone or not loaded yet
                same_source = False
            if same_source:
                self._on_snapshot_message(msg)
                return
        frame = get_el("wb-drawio-frame")
        if frame is None:
            return
        action = msg.get("event")
        if action == "init" and not self._drawio_ready:
            self._drawio_ready = True
            frame.contentWindow.postMessage(
                json.dumps({"action": "load", "autosave": 1,
                            "xml": self._drawio_xml}), "*")
        elif action in ("save", "autosave", "exit") and msg.get("xml"):
            self._last_pane_xml = str(msg.get("xml"))
            spawn(self._apply_pane_xml(self._last_pane_xml), "pane-apply")
        elif msg.get("event") == "export" or msg.get("action") == "export":
            # the PNG export response for a pending Accept (WB-035 user root)
            data = msg.get("data")
            if self._pending_save:
                spawn(self._finish_accept(str(data) if data else None),
                      "accept-finish")

    async def _apply_pane_xml(self, xml: str) -> None:
        """Merge pane-edited XML into the staging scene via /api/plan/apply
        (R-2.4: all-or-nothing; warnings surface, nothing silently lands)."""
        from pyodide.http import pyfetch

        try:
            resp = await pyfetch(
                "/api/plan/apply", method="POST",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"xml": xml, "scene": self._scene}),
            )
            data = await resp.json()
        except Exception as e:  # noqa: BLE001 — transport failures surface
            self._flash(f"plan apply failed: {e}", ok=False)
            return
        if not resp.ok or data.get("ok") is not True:
            issues = data.get("issues") or [data.get("error",
                                                    f"HTTP {resp.status}")]
            self._flash("plan apply: " + "; ".join(issues[:4]), ok=False)
            return
        self._scene = data["scene"]
        # the resolved map is stale after pane edits — scene positions are
        # now the truth (they came back through the merge)
        self._resolved = {}
        warns = data.get("warnings") or []
        if warns:
            detail = "; ".join(
                f"{w.get('code')}:{w.get('id')}" for w in warns[:3])
            self._flash(f"plan applied · {len(warns)} warning(s): {detail}",
                        ok=None)
        else:
            self._flash("plan applied", ok=True)
        self._render_scene({"scene": self._scene})
        # Clear the editor's "modified" flag (drawio embed {action:"status"}):
        # its beforeunload handler otherwise confirms every page reload,
        # even though our autosave pipeline already persisted the change
        # server-side (caught live by the owner, 2026-12-03).
        frame = js.document.getElementById("wb-drawio-frame")
        if frame is not None and self._drawio_ready:
            frame.contentWindow.postMessage(
                json.dumps({"action": "status", "modified": False,
                            "message": "applied to the staging scene"}), "*")

    async def _load_confirm_png(self) -> None:
        """WB-035: the Confirm plan preview is the Accept-time PNG export
        from the drawio pane — the real map (layers, grid, assemblies), not
        a schematic canvas. Falls back to the canvas render when no export
        exists yet."""
        from pyodide.http import pyfetch
        import base64

        # reset first: a stale PNG from a previous lineage must never show
        img0 = js.document.getElementById("wb-confirm-plan")
        if img0 is not None:
            img0.style.display = "none"
            img0.removeAttribute("src")
        canvas0 = js.document.getElementById("wb-confirm-canvas")
        if canvas0 is not None:
            canvas0.style.display = "none"
        msg0 = js.document.getElementById("wb-confirm-nomap")
        if msg0 is not None:
            msg0.style.display = "none"
        try:
            resp = await pyfetch("/api/plan/png")
            if not resp.ok:
                # no saved map for THIS lineage (owner decision: a blank pane
                # with the pointer back to Plan — not the schematic canvas)
                if msg0 is not None:
                    msg0.style.display = ""
                return
            try:
                data = await resp.bytes()
            except AttributeError:  # older FetchResponse surface
                data = (await resp.arrayBuffer()).to_bytes()
        except Exception:  # noqa: BLE001 — same blank-pane fallback
            if msg0 is not None:
                msg0.style.display = ""
            return
        img = js.document.getElementById("wb-confirm-plan")
        if img is None:
            return
        img.src = "data:image/png;base64," + base64.b64encode(data).decode()
        img.style.display = ""
        if msg0 is not None:
            msg0.style.display = "none"

    def _canvas_pos(self, event) -> tuple[float, float]:
        canvas = js.document.getElementById("wb-plan-canvas")
        rect = canvas.getBoundingClientRect()
        kx = canvas.width / rect.width
        ky = canvas.height / rect.height
        return (
            (event.clientX - rect.left) * kx,
            (event.clientY - rect.top) * ky,
        )

    def _plan_mousedown(self, event) -> None:
        if self.plan is None or not self._scene or self._busy:
            return
        px, py = self._canvas_pos(event)
        entries = self._plan_entries()
        hit = self.plan.hit_test(entries, px, py)
        if not hit:
            return
        if hit != self._selected:  # R-5: plan click selects everywhere
            self._selected = hit
            self._render_editor()
            self._render_json_pane()
            self._render_plan()
        entry = next(e for e in entries if e["id"] == hit)
        wx, wz = self.plan.to_world(px, py)
        self._drag = {
            "id": hit,
            "dx": entry["x"] - wx,
            "dz": entry["z"] - wz,
        }
        self._ghost = {"id": hit}
        event.preventDefault()

    def _plan_mousemove(self, event) -> None:
        if not self._drag or self.plan is None or not self._scene:
            return
        wx, wz = self.plan.to_world(*self._canvas_pos(event))
        size = self._scene["rooms"][0].get("size") or {}
        sx, sz = size.get("x", 10.0), size.get("z", 10.0)
        obj = self._current_obj()
        anchor = ((obj or {}).get("mount") or {}).get("anchor", "")
        if anchor.startswith("wall"):
            along_x = anchor in ("wall_north", "wall_south")
            half = (sx if along_x else sz) / 2.0
            val = wx if along_x else wz
            self._ghost = {
                "id": self._drag["id"],
                "offset_along": round(max(-half, min(half, val)), 2),
            }
        else:
            nx = max(-sx / 2, min(sx / 2, wx + self._drag["dx"]))
            nz = max(-sz / 2, min(sz / 2, wz + self._drag["dz"]))
            self._ghost = {
                "id": self._drag["id"],
                "x": round(nx, 2),
                "z": round(nz, 2),
            }
        self._render_plan()
        event.preventDefault()

    def _plan_mouseup(self, *_event) -> None:
        """D-2: write the drag result through per mount class, then review
        (the plan re-renders from fresh resolved truth)."""
        if not self._drag:
            return
        obj = self._current_obj()
        ghost = self._ghost
        self._drag = None
        self._ghost = None
        if obj is None or ghost is None or not self._scene:
            self._render_plan()
            return
        mount = obj.get("mount")
        anchor = (mount or {}).get("anchor", "")
        if mount is not None and anchor.startswith("wall"):
            mount["offset_along"] = ghost.get(
                "offset_along", mount.get("offset_along", 0.0)
            )
        else:
            obj["position"]["x"] = ghost.get(
                "x", obj["position"].get("x", 0.0)
            )
            obj["position"]["z"] = ghost.get(
                "z", obj["position"].get("z", 0.0)
            )
        self._flash("applying…", ok=None)
        spawn(self._review(), "review")

    def _rotate_selected(self, step: int) -> None:
        """D-2: yaw in fixed steps on the selected object."""
        obj = self._current_obj()
        if obj is None:
            return
        rd = obj.setdefault(
            "rotation_deg", {"x": 0.0, "y": 0.0, "z": 0.0}
        )
        rd["y"] = (rd.get("y", 0.0) + step) % 360.0
        self._flash("applying…", ok=None)
        spawn(self._review(), "review")

    # ------------------------------------------------------------------
    # WB-040 — Guided Scene Generation (the interview screen; spec R-7.3)
    # ------------------------------------------------------------------
    async def _creator_begin(self) -> None:
        """Start (or resume) the interview for the Title's project."""
        title_el = get_el("wb-title")
        title = (title_el.value if title_el is not None else "") or ""
        out = await Creator().begin(title.strip() or "Sample Scene")
        if not out.get("ok"):
            toast(out.get("error") or "could not start the interview")
            return
        self._creator_project = out.get("project_dir")
        self._creator_state = out.get("state")
        self._creator_labels = out.get("labels") or {}
        self._creator_review = None
        self._creator_render()

    async def _creator_open(self) -> None:
        """Enter hook for the create screen."""
        if not self._creator_project:
            # R-7b discovery: a cold load lost the page-side project id —
            # ask the user root what is still in progress before showing
            # the start screen, so a refresh can never hide a live draft
            out = await Creator().pending()
            self._creator_pendings = (out.get("interviews") or []) \
                if out.get("ok") else []
            self._creator_completed = (out.get("completed") or []) \
                if out.get("ok") else []
            self._creator_render_start()
            return
        out = await Creator().state(self._creator_project)
        if not out.get("ok"):
            toast(out.get("error") or "could not load the interview")
            self._creator_render_start()
            return
        self._creator_state = out.get("state")
        self._creator_labels = out.get("labels") or self._creator_labels
        self._creator_review = None
        self._creator_render()

    def _creator_render_start(self) -> None:
        body = get_el("wb-create-body")
        if body is None:
            return
        pend = self._creator_pendings or []
        rows = []
        for it in pend:
            prog = (str(it.get("settled", 0)) + "/"
                    + str(it.get("total", 8)) + " aspects settled")
            rows.append(
                "<div style='display:flex;gap:8px;align-items:center;"
                "border:1px solid rgba(127,127,127,0.3);border-radius:6px;"
                "padding:8px;margin:6px 0'>"
                "<div style='flex:1'><b>" + _esc(it.get("title"))
                + "</b><div style='font-size:12px;opacity:0.7'>"
                + _esc(prog) + " &middot; "
                + _esc(it.get("status")) + " &middot; last touched "
                + _esc(str(it.get("updated_at") or "")[:16])
                + "</div></div>"
                "<button data-act='resume' data-project='"
                + _esc(it.get("project_dir")) + "' "
                "style='padding:6px 12px'>Resume</button>"
                "<button data-act='fresh' data-project='"
                + _esc(it.get("project_dir")) + "' title='throw this "
                "draft out (archived, not deleted) and start a fresh "
                "interview for it' style='padding:6px 12px'>Start "
                "fresh</button></div>")
        pend_html = ("" if not rows else
                     "<div style='margin-bottom:14px'>"
                     "<b style='font-size:13px'>Continue where you left "
                     "off</b>" + "".join(rows) + "</div>")
        crows = []
        for it in (self._creator_completed or []):
            crows.append(
                "<div style='display:flex;gap:8px;align-items:center;"
                "border:1px solid rgba(127,127,127,0.3);border-radius:6px;"
                "padding:8px;margin:6px 0'>"
                "<div style='flex:1'><b>" + _esc(it.get("title"))
                + "</b><div style='font-size:12px;opacity:0.7'>definition "
                "saved &middot; last touched "
                + _esc(str(it.get("updated_at") or "")[:16])
                + "</div></div>"
                "<button data-act='gen-def' data-project='"
                + _esc(it.get("project_dir")) + "' title='generate a "
                "scene from the saved definition's prompt' "
                "style='padding:6px 12px'>Generate from definition"
                "</button>"
                "<button data-act='reopen' data-project='"
                + _esc(it.get("project_dir")) + "' title='keep iterating: "
                "the interview goes back to offered' "
                "style='padding:6px 12px'>Reopen interview</button></div>")
        comp_html = ("" if not crows else
                     "<div style='margin-bottom:14px'>"
                     "<b style='font-size:13px'>Completed</b>"
                     + "".join(crows) + "</div>")
        body.innerHTML = pend_html + comp_html + (
            "<div style='max-width:720px;font-size:14px;line-height:1.5'>"
            "<b>Guided Scene Generation</b>"
            "<p style='opacity:0.8'>Voluspa interviews you about your "
            "scene, one thing at a time &mdash; what happens here, how big "
            "it is, how it is lit, what is in it &mdash; always with "
            "suggested answers, so you never face a blank page.</p>"
            "<p style='opacity:0.8'>Answer in your own words, click a "
            "suggestion, tell her <i>You decide</i>, or <i>Skip</i> "
            "anything you don't care about. You can paste reference text "
            "at any point; it fills fields, it never invents them. When "
            "the required parts are covered you review the finished "
            "prompt, then generate the scene or save it as a file.</p>"
            "<p style='opacity:0.65;font-size:12px'>You can close this "
            "page at any time &mdash; the interview continues where you "
            "left off. Everything is stored with <i>who decided it</i>: "
            "you, Voluspa, or a source document.</p>"
            "<button data-act='start' style='padding:8px 16px'>"
            "Start the interview</button></div>")

    def _creator_render(self) -> None:
        body = get_el("wb-create-body")
        st = self._creator_state
        if body is None:
            return
        if st is None:
            self._creator_render_start()
            return
        if self._creator_review is not None:
            body.innerHTML = self._creator_review_html()
            return
        parts = ["<div style='max-width:860px'>",
                 "<div style='font-size:12px;opacity:0.75;margin-bottom:8px'>"
                 "Voluspa is writing your scene prompt with you: she asks "
                 "about one thing at a time &mdash; answer in your own "
                 "words, click a suggestion, or tell her to decide. Every "
                 "settled field is listed below with who decided it.</div>",
                 self._creator_progress_html(st),
                 self._creator_transcript_html(st),
                 self._creator_question_html(st),
                 self._creator_offer_html(st),
                 self._creator_draft_html(st),
                 self._creator_source_html()]
        if self._creator_busy:
            parts.append("<div style='opacity:0.7;font-size:13px;"
                         "margin-top:6px'>Voluspa is thinking&hellip;"
                         "</div>")
        parts.append("</div>")
        body.innerHTML = "".join(parts)
        spawn(self._creator_ensure_question(), "creator-ask")
    def _creator_transcript_html(self, st: dict) -> str:
        turns = st.get("turns") or []
        if not turns:
            return ""
        rows = []
        for t in turns[-12:]:
            who = "Voluspa" if t.get("role") == "ai" else "You"
            style = ("opacity:0.85" if t.get("role") == "ai"
                     else "opacity:0.65")
            rows.append(f"<div style='{style};font-size:13px'>"
                        f"<b>{_esc(who)}:</b> {_esc(t.get('text'))}</div>")
        return ("<div style='margin-bottom:10px;border-left:3px solid "
                "rgba(127,127,127,0.35);padding-left:10px'>"
                + "".join(rows) + "</div>")

    def _creator_question_html(self, st: dict) -> str:
        key = st.get("current") or ""
        if not key:
            return ""
        info = (self._creator_labels.get(key) or {})
        label = info.get("label") or key
        qturn = None
        for t in reversed(st.get("turns") or []):
            if t.get("role") == "ai" and t.get("aspect") == key:
                qturn = t
                break
        parts = [f"<div style='font-size:15px;margin:6px 0'><b>"
                 f"{_esc(label)}</b></div>"]
        if qturn is None:
            parts.append("<div style='opacity:0.7;font-size:13px'>"
                         "Voluspa is thinking of her question&hellip;"
                         "</div>")
            return ("<div style='border:1px solid "
                    "rgba(127,127,127,0.3);border-radius:6px;padding:10px;"
                    "margin-bottom:10px'>" + "".join(parts) + "</div>")
        parts.append(f"<div style='font-size:14px'>"
                     f"{_esc(qturn.get('text'))}</div>")
        for opt in (qturn.get("options") or []):
            parts.append(
                "<button data-act='opt' data-text=\"" + _esc(opt)
                + "\" style='display:block;margin:4px 0;padding:6px 12px;"
                  "text-align:left'>" + _esc(opt) + "</button>")
        parts.append(
            "<div style='display:flex;gap:8px;margin-top:8px;flex-wrap:wrap'>"
            "<input id='wb-create-answer' placeholder='or write your own…' "
            "style='flex:1;min-width:240px;padding:6px'>"
            "<button data-act='answer' style='padding:6px 12px'>Answer"
            "</button>"
            "<button data-act='decide' title='Voluspa fills this one, "
            "marked as hers' style='padding:6px 12px'>You decide</button>"
            "<button data-act='skip' title='leave it out of the prompt' "
            "style='padding:6px 12px'>Skip</button></div>"
            "<div style='font-size:12px;opacity:0.65;margin-top:4px'>"
            "Answer in your own words, click a suggestion, or make "
            "Voluspa decide. Skip leaves this out of the prompt.</div>"
            "<div style='margin-top:6px'>"
            "<button data-act='generate' title='stop asking: Voluspa "
            "fills whatever is still open (marked as hers) and you go "
            "straight to the review' style='padding:4px 10px;"
            "font-size:12px'>Finish early &mdash; Voluspa fills the "
            "rest</button> "
            "<button data-act='start-over' title='throw this draft out "
            "(archived, not deleted) and start over' style='padding:4px "
            "10px;font-size:12px'>Start over</button></div>")
        return ("<div style='border:1px solid rgba(127,127,127,0.3);"
                "border-radius:6px;padding:10px;margin-bottom:10px'>"
                + "".join(parts) + "</div>")
    def _creator_offer_html(self, st: dict) -> str:
        if st.get("status") != "offered" or st.get("current"):
            return ""
        buttons = ["<button data-act='generate' "
                   "style='padding:8px 16px'>Generate now</button>",
                   "<button data-act='start-over' title='throw this "
                   "draft out (archived, not deleted) and start over' "
                   "style='padding:8px 16px'>Start over</button>"]
        if not st.get("deeper"):
            buttons.append(
                "<button data-act='deeper' title='also ask about occupants, "
                "exits and materials' style='padding:8px 16px'>"
                "Go deeper</button>")
        return ("<div style='margin:10px 0;display:flex;gap:8px'>"
                "<span style='opacity:0.8;font-size:13px;align-self:center'>"
                "The required aspects are covered.</span>" + "".join(buttons)
                + "</div>")

    def _creator_source_html(self) -> str:
        return ("<details style='border:1px dashed "
                "rgba(127,127,127,0.35);border-radius:6px;padding:8px;"
                "margin:10px 0'>"
                "<summary style='font-size:13px;cursor:pointer'>"
                "Add a source (optional)</summary>"
                "<div style='font-size:12px;opacity:0.7;margin:6px 0'>"
                "Paste a module paragraph or your world notes &mdash; "
                "Voluspa reads it once and fills only what the text "
                "clearly says; those fields are marked as from the "
                "source.</div>"
                "<div style='display:flex;gap:8px;margin-top:6px'>"
                "<input id='wb-create-source-name' placeholder='name' "
                "style='width:160px;padding:4px'>"
                "<textarea id='wb-create-source-text' rows='3' "
                "placeholder='paste the text…' style='flex:1'></textarea>"
                "</div>"
                "<button data-act='source' style='margin-top:6px;"
                "padding:6px 12px'>Read it</button></details>")

    def _creator_draft_html(self, st: dict) -> str:
        colors = {"yours": "#2e7d32", "ai": "#1565c0",
                  "source": "#6a1b9a", "skipped": "#757575"}
        rows = []
        for key, info in (self._creator_labels or {}).items():
            a = (st.get("aspects") or {}).get(key) or {}
            status = a.get("status") or "open"
            if status == "open":
                continue
            value = a.get("value")
            shown = ("; ".join(value) if isinstance(value, list)
                     else str(value or ""))
            color = colors.get(status, "#757575")
            note = f" &middot; {_esc(a.get('note'))}" if a.get("note") else ""
            rows.append(
                f"<div style='font-size:13px;margin:3px 0'>"
                f"<span style='color:{color};font-weight:bold'>"
                f"[{_esc(status)}]</span> <b>{_esc(info.get('label'))}</b>"
                f"{note}: {_esc(shown)}</div>")
        if not rows:
            return ""
        return ("<div style='margin-top:10px'><b style='font-size:13px'>"
                "The draft so far</b>" + "".join(rows) + "</div>")

    def _creator_review_html(self) -> str:
        r = self._creator_review or {}
        warnings = r.get("warnings") or []
        if warnings:
            wrows = "".join(
                "<div style='font-size:13px;color:#b26a00'>&#9888; "
                + _esc(w) + "</div>" for w in warnings)
        else:
            wrows = ("<div style='font-size:13px;color:#2e7d32'>"
                     "No warnings.</div>")
        prompt = r.get("prompt") or ""
        st = r.get("state") or {}
        left = any((a or {}).get("status") == "open"
                   for a in (st.get("aspects") or {}).values())
        back = ("" if not left else
                "<button data-act='back' style='padding:8px 16px'>"
                "Back to the interview</button>")
        return (
            "<div style='max-width:860px'>"
            "<b>Review before anything expensive runs</b>"
            "<div style='opacity:0.7;font-size:12px;margin:4px 0'>"
            "the required aspects are covered (or you chose to finish "
            "early) — this is the prompt Voluspa compiled from your "
            "answers; edit it freely, the edited text is what generates "
            "and what saves</div>"
            "<textarea id='wb-review-prompt' rows='8' style='width:100%;"
            "font-size:13px;border:1px solid rgba(127,127,127,0.3);"
            "border-radius:6px;padding:8px;font-family:sans-serif'>"
            + _esc(prompt) + "</textarea>"
            "<div style='display:flex;gap:8px;margin:8px 0'>"
            "<button data-act='ggenerate' style='padding:8px 16px'>"
            "Generate scene</button>"
            "<button data-act='gsave' style='padding:8px 16px'>"
            "Save to definition file</button>"
            + back +
            "<button data-act='start-over' title='throw this draft out "
            "(archived, not deleted) and start over' style='padding:8px "
            "16px'>Start over</button></div>"
            "<ul style='font-size:12px;opacity:0.65;margin:6px 0;"
            "padding-left:18px'>"
            "<li><b>Generate scene</b> runs the full pipeline now "
            "(intent to solver to catalog to scene).</li>"
            "<li><b>Save to definition file</b> writes this interview's "
            "record — the prompt as edited plus who decided every "
            "field — into the project's definitions folder as a "
            "snapshot you can generate from later; it generates nothing "
            "and does not touch the object catalog.</li>"
            + ("" if not left else
               "<li><b>Back to the interview</b> keeps going — Go "
               "deeper adds the optional aspects.</li>") +
            "</ul>"
            "<div style='margin-top:6px'><b style='font-size:12px'>"
            "Catalog warnings</b></div>"
            "<div style='margin:4px 0'>" + wrows + "</div>"
            "</div>")

    def _creator_progress_html(self, st: dict) -> str:
        """Progress through the available questions (R-7c): the percentage
        uses the full total (Standard + Go deeper) with the break between
        the two kept visible."""
        req_t = opt_t = req_d = opt_d = 0
        for key, info in (self._creator_labels or {}).items():
            a = (st.get("aspects") or {}).get(key) or {}
            settled = a.get("status") not in (None, "open")
            if (info or {}).get("required"):
                req_t += 1
                req_d += 1 if settled else 0
            else:
                opt_t += 1
                opt_d += 1 if settled else 0
        total, done = req_t + opt_t, req_d + opt_d
        pct = round(100 * done / total) if total else 0
        return ("<div style='font-size:12px;margin-bottom:8px'>"
                "<b>Progress: " + str(pct) + "%</b> (" + str(done) + " of "
                + str(total) + " questions) — Standard "
                + str(req_d) + "/" + str(req_t) + " | Go deeper "
                + str(opt_d) + "/" + str(opt_t) + "</div>")

    def _on_create_click(self, ev) -> None:
        """Delegated clicks for the create screen (the history-list pattern)."""
        btn = closest(ev, "[data-act]")
        if btn is None:
            return
        act = attr(btn, "data-act")
        if act == "start":
            spawn(self._creator_begin(), "creator")
        elif act == "opt":
            spawn(self._creator_answer(str(attr(btn, "data-text"))),
                  "creator")
        elif act == "answer":
            el = get_el("wb-create-answer")
            text = (el.value if el is not None else "").strip()
            if text:
                spawn(self._creator_answer(text), "creator")
        elif act == "decide":
            spawn(self._creator_answer("", action="decide"), "creator")
        elif act == "skip":
            spawn(self._creator_answer("", action="skip"), "creator")
        elif act == "deeper":
            spawn(self._creator_answer("", action="deeper"), "creator")
        elif act == "generate":
            spawn(self._creator_answer("", action="generate"), "creator")
        elif act == "source":
            name = get_el("wb-create-source-name")
            text = get_el("wb-create-source-text")
            body = (text.value if text is not None else "").strip()
            if body:
                spawn(self._creator_source(
                    (name.value if name is not None else "") or "source.txt",
                    body), "creator")
        elif act == "back":
            self._creator_review = None
            self._creator_render()
        elif act == "gen-def":
            spawn(self._creator_generate_definition(
                str(attr(btn, "data-project"))), "creator")
        elif act == "reopen":
            spawn(self._creator_reopen(
                str(attr(btn, "data-project"))), "creator")
        elif act == "resume":
            spawn(self._creator_resume(
                str(attr(btn, "data-project"))), "creator")
        elif act == "fresh":
            spawn(self._creator_start_fresh(
                str(attr(btn, "data-project"))), "creator")
        elif act == "start-over":
            if js.confirm("Throw out this draft and start the interview "
                          "over? The current draft is archived, not "
                          "deleted."):
                spawn(self._creator_start_fresh(
                    self._creator_project or ""), "creator")
        elif act == "gsave":
            spawn(self._creator_save(), "creator")
        elif act == "ggenerate":
            self._creator_generate_from_review()

    async def _creator_answer(self, text: str, action: str = "answer") -> None:
        if not self._creator_project or self._creator_busy:
            return
        self._creator_halt = False
        self._creator_busy = True
        self._set_gen("Interview: writing down your answer…")
        try:
            async for ev in Creator().answer(self._creator_project, text,
                                             action):
                self._creator_handle_event(ev)
        finally:
            self._creator_busy = False
        # the result event fired while busy was still set, so the ensure
        # spawned from render was a no-op — chain the next question from
        # HERE, after the guard clears (the 2026-12-06 live-pass deadlock)
        self._set_gen("Ready (local LLM, 30-60s)")
        await self._creator_ensure_question()

    async def _creator_source(self, name: str, text: str) -> None:
        if not self._creator_project or self._creator_busy:
            return
        self._creator_halt = False
        self._creator_busy = True
        self._set_gen("Interview: reading the source…")
        try:
            async for ev in Creator().source(self._creator_project, name,
                                             text):
                self._creator_handle_event(ev)
        finally:
            self._creator_busy = False
        self._set_gen("Ready (local LLM, 30-60s)")
        await self._creator_ensure_question()

    def _creator_handle_event(self, ev: dict) -> None:
        kind = (ev or {}).get("type")
        if kind == "result":
            self._creator_halt = False
            self._creator_state = ev.get("state")
            self._creator_labels = ev.get("labels") or self._creator_labels
            if (self._creator_state or {}).get("status") == "offered" \
                    and not (self._creator_state or {}).get("current"):
                spawn(self._creator_review_load(), "creator-review")
            else:
                self._creator_review = None
                self._creator_render()
        elif kind == "error":
            self._creator_halt = True   # no auto-retry after a failure
            toast(ev.get("error") or "the step failed")
            spawn(self._creator_refresh(), "creator")

    async def _creator_refresh(self) -> None:
        if not self._creator_project:
            return
        out = await Creator().state(self._creator_project)
        if out.get("ok"):
            self._creator_state = out.get("state")
            self._creator_labels = out.get("labels") or self._creator_labels
            self._creator_render()

    async def _creator_review_load(self) -> None:
        out = await Creator().review(self._creator_project)
        if out.get("ok"):
            self._creator_review = out
        self._creator_render()

    def _creator_generate_from_review(self) -> None:
        """The review page's primary button: the compiled prompt goes to
        the EXISTING generation flow (D-1 — downstream unchanged)."""
        prompt = ""
        el = get_el("wb-review-prompt")
        if el is not None:
            prompt = (el.value or "").strip()
        if not prompt:
            prompt = (self._creator_review or {}).get("prompt") or ""
        if not prompt:
            toast("nothing to generate — the interview has no settled "
                  "prompt yet")
            return
        self.go("scene")
        spawn(self._generate(prompt), "generate")

    async def _creator_ask(self) -> None:
        """Fetch the next question (the engine picks the aspect)."""
        if not self._creator_project or self._creator_busy:
            return
        self._creator_halt = False
        self._creator_busy = True
        self._set_gen("Interview: asking the next question…")
        try:
            async for ev in Creator().ask(self._creator_project):
                self._creator_handle_event(ev)
        finally:
            self._creator_busy = False
        self._set_gen("Ready (local LLM, 30-60s)")
        await self._creator_ensure_question()

    async def _creator_ensure_question(self) -> None:
        """The interview must never sit without a question to answer: after
        Start, after every recorded step, and on reopen, if we are still in
        the asking state and no AI turn for the current aspect is on
        screen, fetch the next question (R-7.3's never-idle rule, UI
        side)."""
        st = self._creator_state
        if (not st or self._creator_review is not None
                or st.get("status") != "asking" or self._creator_busy
                or self._creator_halt):
            return
        key = st.get("current") or ""
        if key and any(turn.get("role") == "ai"
                       and turn.get("aspect") == key
                       for turn in st.get("turns") or []):
            return                      # the question is already on screen
        await self._creator_ask()

    async def _creator_generate_definition(self, project_dir: str) -> None:
        """Generate straight from a saved definition's prompt (R-7d)."""
        # the Title follows the project — the History row names it
        row = next((c for c in (self._creator_completed or [])
                    if c.get("project_dir") == project_dir), None)
        title = (row or {}).get("title") or ""
        if title:
            title_el = get_el("wb-title")
            if title_el is not None:
                title_el.value = title
            self._project_title = title
        out = await Creator().definition_prompt(project_dir)
        if not out.get("ok"):
            toast(out.get("error") or "no definition found")
            return
        self.go("scene")
        spawn(self._generate(out.get("prompt") or ""), "generate")

    async def _creator_reopen(self, project_dir: str) -> None:
        """Reopen a saved interview: back to offered, keep iterating."""
        out = await Creator().reopen(project_dir)
        if not out.get("ok"):
            toast(out.get("error") or "could not reopen")
            return
        self._creator_project = out.get("project_dir") or project_dir
        self._creator_state = out.get("state")
        self._creator_labels = out.get("labels") or self._creator_labels
        self._creator_review = None
        title = (out.get("state") or {}).get("title") or ""
        if title:
            title_el = get_el("wb-title")
            if title_el is not None:
                title_el.value = title
            self._project_title = title
        self._creator_render()

    async def _creator_resume(self, project_dir: str) -> None:
        """Resume one pending interview from the cold-load card."""
        out = await Creator().state(project_dir)
        if not out.get("ok"):
            toast(out.get("error") or "could not load that interview")
            return
        self._creator_project = out.get("project_dir") or project_dir
        self._creator_state = out.get("state")
        self._creator_labels = out.get("labels") or self._creator_labels
        self._creator_review = None
        title = (out.get("state") or {}).get("title") or ""
        if title:
            title_el = get_el("wb-title")
            if title_el is not None:
                title_el.value = title
            self._project_title = title
        self._creator_render()

    async def _creator_start_fresh(self, project_dir: str) -> None:
        """Archive the live draft and start a fresh interview for the
        same project (R-7b's Start over, at every step)."""
        out = await Creator().start_over(project_dir)
        if not out.get("ok"):
            toast(out.get("error") or "could not start over")
            return
        self._creator_project = out.get("project_dir") or project_dir
        self._creator_state = out.get("state")
        self._creator_labels = out.get("labels") or self._creator_labels
        self._creator_review = None
        title = (out.get("state") or {}).get("title") or ""
        if title:
            title_el = get_el("wb-title")
            if title_el is not None:
                title_el.value = title
            self._project_title = title
        self._creator_render()

    # ------------------------------------------------------------------
    # WB-041 — the file explorer, fused into the history rows
    # ------------------------------------------------------------------
    @staticmethod
    def _files_norm(s: str) -> str:
        import re as _re

        return _re.sub(r"[^a-z0-9]+", "", (s or "").lower())

    async def _load_files_tree(self) -> dict:
        return await Files().tree()

    def _files_row_tree_html(self, proj: dict) -> str:
        """The collapsible file listing for one project row, and the
        slideshow list for its floating preview (spec R-2a)."""
        folder = proj.get("id") or ""
        slides = []
        kids = []
        for child in proj.get("items") or []:
            kind = child.get("kind") or ""
            if kind == "interview-live":
                kids.append(
                    "<div style='font-size:12px;padding:2px 0'>"
                    "<span class='mdi-chat-question-outline'></span> <b>"
                    "Live interview</b> — "
                    + _esc(str(child.get("status") or "?"))
                    + ", " + str(child.get("turns") or 0) + " turns "
                    + "<span style='opacity:0.6'>(never deleted here — "
                    "Start over archives it)</span></div>")
                continue
            if kind != "group":
                continue
            rows = []
            for item in child.get("items") or []:
                if item.get("kind") == "build":
                    # a build DIRECTORY: nothing to preview (it once landed
                    # in the slideshow as a dead slide), but the listing row
                    # stays — it is the door to the build's files and its
                    # delete (owner, 2026-12-18: the blanket skip left every
                    # Godot-builds group expandable but empty)
                    files_bit = (f" · {item.get('files')} files"
                                 if item.get("files") is not None else "")
                    rows.append(
                        "<div style='font-size:12px;padding:2px 0 2px 34px'>"
                        + "<span class='mdi mdi-cube-outline' "
                        "style='opacity:0.7;margin-right:4px'></span>"
                        + _esc(item.get("label"))
                        + f" <span style='opacity:0.55'>{files_bit}</span>"
                        + " <button data-f-act='delbuild' data-f-path='"
                        + _esc(item.get("id"))
                        + "' style='padding:1px 8px;color:#ff8a80'>"
                        "Delete</button></div>")
                    continue
                if item.get("png"):
                    # WB-041 phase 2 (R-P2.3, owner feedback): the map's
                    # slide is the png picture - the separate xml slide was
                    # noise (the Plan pane is where xml is edited)
                    slides.append({**item, "png": item["png"]})
                else:
                    slides.append(item)
                size = item.get("size") or 0
                size_bit = (f"{size / 1024:.1f} KB" if size >= 1024
                            else f"{size} B")
                files_bit = (f" · {item.get('files')} files"
                             if item.get("files") is not None else "")
                icon_html = ("<span class='mdi mdi-map' "
                             "style='opacity:0.7;margin-right:4px'></span>"
                             if item.get("kind") == "map" else "")
                rows.append(
                    "<div data-f-act='open' data-f-folder='"
                    + _esc(folder) + "' data-f-path='"
                    + _esc(item.get("id")) + "' data-f-kind='"
                    + _esc(item.get("kind"))
                    + "' style='font-size:12px;padding:2px 0 2px 34px;"
                    "cursor:pointer'>"
                    + icon_html
                    + _esc(item.get("label"))
                    + f" <span style='opacity:0.55'>{size_bit}{files_bit}"
                    + "</span></div>")
            kids.append(
                "<details style='margin:2px 0 2px 12px'>"
                "<summary style='font-size:12px;cursor:pointer;"
                "opacity:0.85'>"
                + _esc(child.get("label")) + "</summary>"
                + "".join(rows) + "</details>")
        # WB-041 phase 2 (owner redesign): this scene's own unclaimed
        # builds render here, inside the scene - "import into this scene"
        # is literally where the scene is
        unclaimed = (getattr(self, "_files_unclaimed_by_project", {})
                     or {}).get(folder) or []
        if unclaimed:
            urows = []
            for b in unclaimed:
                urows.append(
                    "<div data-f-act='importb' data-f-path='"
                    + _esc(b) + "' style='font-size:12px;padding:2px 0 "
                    "2px 34px;cursor:pointer'>"
                    "<span class='mdi mdi-cube-outline' "
                    "style='opacity:0.7;margin-right:4px'></span>"
                    + _esc(b)
                    + " <span style='opacity:0.55'>- Import into this "
                    "scene</span></div>")
            kids.append(
                "<details style='margin:2px 0 2px 12px'>"
                "<summary style='font-size:12px;cursor:pointer;"
                "opacity:0.85'><span class='mdi mdi-cube-outline'></span> "
                "Unclaimed builds (" + str(len(unclaimed))
                + ") - the builder ran, the export never happened</summary>"
                + "".join(urows) + "</details>")
        self._files_slides[folder] = slides
        return ("<div id='wb-files-of-"
                + _esc(folder)
                + "' style='display:none;padding:4px 0 4px 14px'>"
                + "".join(kids) + "</div>")

    async def _adopt_folder(self, folder: str) -> None:
        """WB-041 phase 2 (R-P2.5): mint a History row for an orphan."""
        out = await Files().adopt(folder)
        if out.get("ok"):
            self._flash("adopted: " + str(out.get("id") or ""), ok=True)
            await self._render_history()
        else:
            self._flash(out.get("error") or "adopt failed", ok=False)

    async def _delete_project_folder(self, folder: str) -> None:
        """WB-041 phase 2 (R-P2.1): remove an unreferenced folder."""
        out = await Files().delete(folder)
        if out.get("ok"):
            self._flash("deleted folder: " + folder, ok=True)
            await self._render_history()
        else:
            self._flash(out.get("error") or "delete failed", ok=False)

    async def _delete_build_folder(self, path: str) -> None:
        """Remove one Godot build folder — the delete door behind the
        History listing's build rows (owner, 2026-12-18)."""
        out = await Files().delete(path)
        if out.get("ok"):
            self._flash("deleted build: " + path, ok=True)
            await self._render_history()
        else:
            self._flash(out.get("error") or "delete failed", ok=False)

    async def _discard_build(self, build_id: str) -> None:
        """WB-041 phase 2: remove one orphaned outbox build."""
        out = await Files().discard_build(build_id)
        if out.get("ok"):
            self._flash("discarded: " + build_id, ok=True)
            await self._render_history()
        else:
            self._flash(out.get("error") or "discard failed", ok=False)

    async def _discard_builds(self) -> None:
        """WB-041 phase 2: clear the outbox spool of builds no project
        holds - the November-era copies the Unclaimed block surfaced."""
        out = await Files().discard_builds()
        if out.get("ok"):
            self._flash("discarded " + str(out.get("discarded", 0))
                        + " unclaimed builds", ok=True)
            await self._render_history()
        else:
            self._flash(out.get("error") or "discard failed", ok=False)

    async def _import_build(self, build_id: str) -> None:
        """WB-041 phase 2 (R-P2.4): catch-up export of an outbox build."""
        out = await Files().import_build(build_id)
        if out.get("ok"):
            self._flash("imported: " + str(out.get("path") or build_id),
                        ok=True)
            await self._render_history()
        else:
            self._flash(out.get("error") or "import failed", ok=False)

    def _files_toggle(self, folder: str) -> None:
        el = js.document.getElementById("wb-files-of-" + folder)
        if not el:      # Pyodide: a miss is JsNull — falsy, but not None
            return
        el.style.display = "" if el.style.display == "none" else "none"

    def _on_files_click(self, ev) -> None:
        btn = closest(ev, "[data-f-act]")
        if btn is None:
            return
        act = attr(btn, "data-f-act")
        if act == "toggle":
            self._files_toggle(str(attr(btn, "data-f-folder")))
            return
        path = str(attr(btn, "data-f-path"))
        folder = str(attr(btn, "data-f-folder")) if act in (
            "open", "prev", "next", "del", "del-yes", "gen") else ""
        if act == "discardbuild":
            build = str(attr(btn, "data-f-path") or "")
            self._confirm_show(
                "Discard this orphaned build? It belongs to no scene on "
                "this page. This cannot be undone.",
                {"kind": "discardbuild", "build": build})
            return
        if act == "discardbuilds":
            self._confirm_show(
                "Discard every unclaimed build in the outbox? These are "
                "spool copies no project holds - the count is on the "
                "button. This cannot be undone.",
                {"kind": "discardbuilds"})
            return
        if act == "adopt":
            f_folder = str(attr(btn, "data-f-folder") or "")
            self._confirm_show(
                "Adopt this project folder? A History row is minted for "
                "it from its definition and build, and it joins the "
                "History page.",
                {"kind": "adopt", "folder": f_folder})
            return
        if act == "delfolder":
            f_folder = str(attr(btn, "data-f-folder") or "")
            self._confirm_show(
                "Delete this project folder and everything in it? "
                "This cannot be undone.",
                {"kind": "delfolder", "folder": f_folder})
            return
        if act == "importb":
            build = str(attr(btn, "data-f-path") or "")
            self._confirm_show(
                "Import this build into its project's godot folder and "
                "mark the scene built?",
                {"kind": "importb", "build": build})
            return
        if act == "delbuild":
            self._confirm_show(
                "Delete this Godot build folder (the scene files inside "
                "it)? The History row stays. This cannot be undone.",
                {"kind": "delbuild", "path": path})
            return
        if act == "open":
            self._files_open(path, folder)
        elif act == "prev":
            self._files_slide(-1)
        elif act == "next":
            self._files_slide(1)
        elif act == "del":
            if self._files_armed == path:
                spawn(self._files_delete(path, folder), "files")
            else:
                self._files_armed = path
                self._files_show()
        elif act == "del-yes":
            spawn(self._files_delete(path, folder), "files")
        elif act == "gen":
            spawn(self._files_generate(path), "files")
        elif act == "close":
            overlay = get_el("wb-files-overlay")
            if overlay is not None:
                overlay.style.display = "none"
            self._files_armed = None

    def _files_open(self, path: str, folder: str) -> None:
        slides = self._files_slides.get(folder) or []
        self._files_slide_folder = folder
        self._files_slide_i = next(
            (i for i, s in enumerate(slides) if s.get("id") == path), 0)
        overlay = get_el("wb-files-overlay")
        if overlay is not None:
            overlay.style.display = "block"
        self._files_armed = None
        self._files_show()

    def _files_slide(self, delta: int) -> None:
        slides = self._files_slides.get(self._files_slide_folder or "")
        if not slides:
            return
        self._files_slide_i = max(0, min(
            self._files_slide_i + delta, len(slides) - 1))
        self._files_armed = None
        self._files_show()

    def _files_show(self) -> None:
        slides = self._files_slides.get(self._files_slide_folder or "")
        box = get_el("wb-files-overlay-box")
        if box is None:
            return
        if not slides:
            box.innerHTML = ""
            return
        entry = slides[min(self._files_slide_i, len(slides) - 1)]
        pos = f"{self._files_slide_i + 1} of {len(slides)}"
        spawn(self._files_render_slide(
            entry.get("id") or "", entry, pos), "files")

    async def _files_render_slide(self, path: str, entry: dict,
                                  pos: str) -> None:
        # WB-041 phase 2 (R-P2.3): a map slide with a png twin previews the
        # picture; the xml slide (same row, no png field) shows the source
        # The render sequence guard (owner finding 2026-12-10: rapid
        # Prev/Next clicks spawned overlapping renders and the older one
        # could finish last, showing a stale slide — one click looked dead).
        self._files_render_seq = getattr(self, "_files_render_seq", 0) + 1
        seq = self._files_render_seq
        out = await Files().preview(entry.get("png") or path)
        if seq != getattr(self, "_files_render_seq", seq):
            return                      # a newer render superseded this one
        box = get_el("wb-files-overlay-box")
        if box is None:
            return
        if not out.get("ok"):
            box.innerHTML = ("<div style='font-size:13px'>"
                             + _esc(out.get("error") or "could not open")
                             + "</div>")
            return
        kind = entry.get("kind") or ""
        if kind == "map" and not entry.get("png"):
            # WB-041 phase 2 (owner request): API-generated maps have no
            # png twin (the pane's export only runs for page scenes) — the
            # FIRST OPEN renders it automatically; no button, no XML wall
            pending = getattr(self, "_files_snapshot_pending", None)
            if not pending or pending.get("path") != path:
                spawn(self._files_snapshot(path), "map snapshot")
            body = ("<div style='font-size:13px;opacity:0.75'>"
                    "Rendering the png snapshot of this map…</div>")
            box.innerHTML = (
                "<div style='display:flex;gap:8px;align-items:center'>"
                "<b style='font-size:12px;flex:1;word-break:break-all' "
                "title='" + _esc(path) + "'>"
                + _esc(entry.get("label") or path) + "</b>"
                "<span style='font-size:12px;opacity:0.7'>" + pos
                + "</span>"
                "<button data-f-act='close' style='padding:4px 10px'>"
                "&#10005;</button></div>"
                "<div style='margin:8px 0'>" + body + "</div>")
            return
        if out.get("image") and out.get("raw_url"):
            # WB-041 phase 2 (R-P2.3): images preview as <img> — the raw
            # route serves the bytes same-origin
            body = ("<img src='" + _esc(out.get("raw_url"))
                    + "' alt='" + _esc(entry.get("label") or path)
                    + "' style='max-width:78vw;max-height:60vh;"
                    "object-fit:contain'>")
        elif out.get("previewable"):
            body = ("<pre style='font-size:12px;background:"
                    "rgba(127,127,127,0.15);padding:8px;border-radius:6px;"
                    "white-space:pre-wrap;max-height:46vh;overflow:auto'>"
                    + _esc(out.get("text"))
                    + ("&hellip; (truncated)" if out.get("truncated")
                       else "") + "</pre>")
        else:
            body = ("<div style='font-size:13px;opacity:0.75'>Binary file ("
                    + str(out.get("size", 0)) + " bytes) &mdash; no preview "
                    "in this phase.</div>")
        folder = self._files_slide_folder or ""
        armed = self._files_armed == path
        if armed:
            warn = ("<div style='font-size:13px;color:#ff8a80;"
                    "margin-bottom:6px'>Really delete this artifact? This "
                    "cannot be undone.</div>")
            del_ui = ("<button data-f-act='del-yes' data-f-path='" + path
                      + "' data-f-folder='" + folder
                      + "' style='padding:6px 12px;color:#ff8a80'>"
                      "Yes, delete it</button>")
        else:
            warn = ""
            del_ui = ("<button data-f-act='del' data-f-path='" + path
                      + "' data-f-folder='" + folder
                      + "' style='padding:6px 12px;color:#ff8a80'>"
                      "Delete</button>")
        generate = ("" if kind != "definition" else
                    "<button data-f-act='gen' data-f-path='" + path
                    + "' data-f-folder='" + folder
                    + "' style='padding:6px 12px'>Generate from this "
                    "definition</button>")
        # WB-041 phase 2: a map can always (re)snapshot its png twin -
        # API-generated maps have none (the pane's export only runs for
        # page scenes), and older twins can be refreshed

        box.innerHTML = (
            "<div style='display:flex;gap:8px;align-items:center'>"
            "<b style='font-size:12px;flex:1;word-break:break-all' title='"
            + _esc(path) + "'>"
            + _esc(entry.get("label") or path) + "</b>"
            "<span style='font-size:12px;opacity:0.7'>" + pos + "</span>"
            "<button data-f-act='close' style='padding:4px 10px'>"
            "&#10005;</button></div>"
            "<div style='margin:8px 0'>" + body + "</div>"
            + warn
            + "<div style='display:flex;gap:6px;align-items:center'>"
            "<button data-f-act='prev' style='padding:6px 12px'>&#8249; "
            "Prev</button>"
            "<button data-f-act='next' style='padding:6px 12px'>Next "
            "&#8250;</button>"
            "<span style='flex:1'></span>" + del_ui + generate
            + "</div>")

    async def _files_delete(self, path: str, folder: str) -> None:
        out = await Files().delete(path)
        self._files_armed = None
        if not out.get("ok"):
            toast(out.get("error") or "delete failed")
            return
        toast("deleted: " + ", ".join(out.get("removed") or [path]))
        await self._render_history()

    async def _files_generate(self, path: str) -> None:
        out = await Files().definition_prompt(path)
        if not out.get("ok"):
            toast(out.get("error") or "could not read the definition")
            return
        title = out.get("title") or ""
        if title:
            title_el = get_el("wb-title")
            if title_el is not None:
                title_el.value = title
            self._project_title = title
        self.go("scene")
        spawn(self._generate(out.get("prompt") or ""), "generate")
    def _confirm_show(self, message: str, action: dict) -> None:
        """The generic confirm modal (R-2a live pass): no more trapped
        armed buttons — Confirm and Cancel are always available."""
        self._confirm_action = action
        box = get_el("wb-confirm-box")
        overlay = get_el("wb-confirm-overlay")
        if box is None or overlay is None:
            return
        box.innerHTML = (
            "<div style='font-size:14px;line-height:1.5'>" + _esc(message)
            + "</div>"
            "<div style='display:flex;gap:8px;margin-top:12px'>"
            "<button data-c-act='yes' style='padding:6px 16px;"
            "color:#ff8a80'>Confirm</button>"
            "<button data-c-act='cancel' style='padding:6px 16px;"
            "margin-left:6px'>Cancel</button></div>")
        overlay.style.display = "block"

    def _on_confirm_click(self, ev) -> None:
        btn = closest(ev, "[data-c-act]")
        if btn is None:
            return
        act = attr(btn, "data-c-act")
        overlay = get_el("wb-confirm-overlay")
        action = self._confirm_action or {}
        self._confirm_action = None
        if overlay is not None:
            overlay.style.display = "none"
        if act == "yes" and action.get("kind") == "history":
            spawn(self._delete_history(
                str(action.get("hid") or ""),
                str(action.get("folder") or ""),
                str(action.get("built") or "")), "history delete")
        elif act == "yes" and action.get("kind") == "adopt":
            spawn(self._adopt_folder(
                str(action.get("folder") or "")), "folder adopt")
        elif act == "yes" and action.get("kind") == "delfolder":
            spawn(self._delete_project_folder(
                str(action.get("folder") or "")), "folder delete")
        elif act == "yes" and action.get("kind") == "importb":
            spawn(self._import_build(
                str(action.get("build") or "")), "build import")
        elif act == "yes" and action.get("kind") == "delbuild":
            spawn(self._delete_build_folder(
                str(action.get("path") or "")), "build delete")
        elif act == "yes" and action.get("kind") == "discardbuilds":
            spawn(self._discard_builds(), "builds discard")
        elif act == "yes" and action.get("kind") == "discardbuild":
            spawn(self._discard_build(
                str(action.get("build") or "")), "build discard")

    async def _creator_save(self) -> None:
        """The review page's Save: writes the definition file (snapshot
        convention) and marks the interview saved (spec R-6/R-7.3)."""
        prompt = ""
        el = get_el("wb-review-prompt")
        if el is not None:
            prompt = (el.value or "").strip()
        out = await Creator().save(self._creator_project, prompt)
        if out.get("ok"):
            self._creator_state = out.get("state")
            toast("definition saved: " + str(out.get("path") or ""))
            self._creator_render()
        else:
            toast(out.get("error") or "save failed")
