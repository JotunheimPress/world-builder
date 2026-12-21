"""WB-042 slice 3: generations — the kick-off/report pair (spec §4, amended A-1).

A generation is a **job**: `POST /api/v1/generations` answers 202 at once and the
pipeline runs in-process, one at a time (KoboldCPP is single-tenant — later jobs
queue, R-13). Status and the final artifact report live in the **same history
index the page reads** (`appcode/scenestate.py`), so an API generation appears in
the World Builder History like any other (R-17) and a page reload shows the same
state (R-14).

Shape: the runner knows the stage sequence; everything else is injected.
`GenerationStore` is the history index behind four callables (the real one
adapts `scenestate`); `Steps` is the pipeline behind seven (the real ones compose
`engine.scene_pipeline`, `engine.drawio` and `userdata` — the same functions the
page's routes call, without the page's session state). Tests wire fakes for both.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Optional

from engine.api import Problem, page, stamp_key

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,119}$")      # a history id (scenestate's rule)
IN_FLIGHT = ("queued", "generating", "planning", "building")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _repo_dir(env: str, default: str) -> Path:
    root = Path(__file__).resolve().parent.parent
    return Path(os.environ.get(env) or (root / default))


@dataclass
class GenerationStore:
    """The history index behind four callables (spec R-14; the real one adapts
    `scenestate`: record_generated / list_generated / load_generated /
    update_generated). `new` records a stub payload and returns its history id
    (`""` when the index refused); `patch` merges fields onto one record."""
    new: Callable[[dict], str]
    all: Callable[[], list]
    one: Callable[[str], Optional[dict]]
    patch: Callable[[str, dict], bool]


@dataclass
class Steps:
    """The pipeline behind seven async callables (R-13: the same path the page
    uses). `generate` answers a full history payload (scene included), merged
    into the job's own history record (the `hid` argument — scenestate's
    `build_payload` would otherwise mint a second record); `render`
    answers `{"xml": …, "scene": …}` — the drawio XML **and the applied model**
    (render → `from_drawio` merge, the page's plan-apply semantics: the merged
    model is what the Godot builder consumes, floors and all); `save_drawio`
    mints the project folder on first save (A-1: that's when the generation
    gains its `project_id`); `save_definition` snapshots the input text as the
    project's definition file (restore-into-plan); `await_build` polls the
    outbox for the builder's `scene_001.tscn` and answers the build dir's name
    or None."""
    generate: Callable[[str, str, Optional[int], str], Awaitable[dict]]
    render: Callable[[dict, str], Awaitable[dict]]
    save_drawio: Callable[[Optional[str], str, str], Awaitable[dict]]
    save_definition: Callable[[str, str, str], Awaitable[str]]
    handoff: Callable[[dict, str], Awaitable[dict]]
    await_build: Callable[[float, float], Awaitable[Optional[str]]]
    export: Callable[[str, str, str], Awaitable[dict]]
    file_count: Callable[[str], Awaitable[int]]


class StepFailure(Exception):
    """A stage failed; `stage` names where, `reason` is for the caller's human."""

    def __init__(self, stage: str, reason: str):
        super().__init__(reason)
        self.stage, self.reason = stage, reason


def stub_payload(text: str, mode: str, seed: Optional[int]) -> dict:
    """The pre-generation history record: the name is minted from the text so
    the history id is meaningful before the model has answered."""
    name = " ".join((text or "").split()[:6]).title() or "Scene"
    payload: dict = {"scene": {"name": name}, "prompt": text,
                     "input_mode": mode, "api_status": "queued", "api_stage": "",
                     "api_created_at": _now(), "api_updated_at": _now()}
    if seed is not None:
        payload["seed"] = seed
    return payload


def resource(p: dict, hid: str = "") -> dict:
    """The generation resource (spec R-15) from a history payload. The id is
    the caller's knowledge (scenestate keys records by filename, it doesn't
    store the id inside)."""
    status = p.get("api_status") or "queued"
    out = {"id": hid or p.get("id") or "","status": status, "stage": p.get("api_stage") or "",
           "input_mode": p.get("input_mode") or "prompt",
           "project_id": p.get("project_dir") or None,
           "created_at": p.get("api_created_at"), "updated_at": p.get("api_updated_at"),
           "name": (p.get("scene") or {}).get("name") or "Untitled scene"}
    if p.get("api_queue_position") is not None:
        out["queue_position"] = p["api_queue_position"]   # R-13, surfaced
    if status == "failed":
        out["error"] = p.get("api_error") or ""
    if status == "done":
        out["result"] = p.get("api_result") or {}
    return out


class GenerationRunner:
    """One lane: submits enqueue, a single worker task runs them in order
    (R-13). A job's failure is a status on its resource, never an HTTP error
    (R-18), and a crashing stage must never kill the worker."""

    def __init__(self, store: GenerationStore, steps: Steps,
                 build_timeout_s: float = 900.0, poll_s: float = 2.0):
        self.store, self.steps = store, steps
        self.build_timeout_s, self.poll_s = build_timeout_s, poll_s
        self._queue: asyncio.Queue = asyncio.Queue()
        self._worker: Optional[asyncio.Task] = None

    async def submit(self, text: str, mode: str, seed: Optional[int] = None,
                     project_title: str = "") -> dict:
        hid = self.store.new(stub_payload(text, mode, seed))
        if not hid:
            raise Problem("unavailable", "the history index refused the generation")
        self.store.patch(hid, {"api_queue_position": self._queue.qsize()})
        await self._queue.put((hid, text, mode, seed, project_title))
        self._ensure_worker()
        return resource(self.store.one(hid) or {}, hid)

    def _ensure_worker(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._work())

    async def wait_idle(self) -> None:
        await self._queue.join()

    async def _work(self) -> None:
        while True:
            hid, text, mode, seed, project_title = await self._queue.get()
            try:
                await self._run(hid, text, mode, seed, project_title)
            except StepFailure as e:
                self.store.patch(hid, {"api_status": "failed", "api_stage": e.stage,
                                       "api_error": e.reason, "api_updated_at": _now()})
            except Exception as e:  # noqa: BLE001 - a job must never kill the worker
                stage = (self.store.one(hid) or {}).get("api_stage") or "unknown"
                self.store.patch(hid, {"api_status": "failed", "api_stage": stage,
                                       "api_error": f"{type(e).__name__}: {e}",
                                       "api_updated_at": _now()})
            finally:
                self._queue.task_done()

    async def _patch(self, hid: str, **fields) -> None:
        fields["api_updated_at"] = _now()
        self.store.patch(hid, fields)

    async def _run(self, hid: str, text: str, mode: str, seed: Optional[int],
                   project_title: str = "") -> None:
        await self._patch(hid, api_status="generating", api_stage="asking the model")
        payload = await self.steps.generate(text, mode, seed, hid,
                                            project_title=project_title)
        payload.pop("history_id", None)
        self.store.patch(hid, {**payload, "api_status": "planning",
                               "api_stage": "rendering the plan"})
        scene = payload.get("scene") or {}
        title = (payload.get("project_title") or scene.get("name") or "Scene").strip()

        xml = (await self.steps.render(scene, title))
        applied = xml.get("scene") if isinstance(xml, dict) else None
        xml_text = xml.get("xml") if isinstance(xml, dict) else xml
        if applied is not None:
            # the applied model is what the builder consumes and what History
            # restores — store it, so a failed build still leaves the truth
            self.store.patch(hid, {"scene": applied})
            scene = applied
        saved = await self.steps.save_drawio(None, title, xml_text)
        definition = await self.steps.save_definition(saved["project_dir"],
                                                      title, text)
        await self._patch(hid, project_title=title, project_dir=saved["project_dir"],
                          drawio_file=saved["path"], definition_file=definition,
                          api_status="building",
                          api_stage="waiting for the Godot build")

        since = time.time()
        await self.steps.handoff(scene, hid)
        built = await self.steps.await_build(since, self.build_timeout_s)
        if built is None:
            raise StepFailure("building", "the Godot build didn't come back in time")
        exported = await self.steps.export(saved["project_dir"], built, title)
        n = await self.steps.file_count(saved["project_dir"])
        await self._patch(hid, api_status="done", api_stage="", api_result={
            "project_id": saved["project_dir"],
            "project_folder": saved["project_dir"],
            "godot": {"path": exported["path"], "scene_file": exported["scene_file"]},
            "drawio": {"path": saved["path"]},
            "definition": {"path": definition},
            "png": _plan_png(saved["project_dir"], scene),
            "files": n,
        })


class Generations:
    """The router's view (WBDeps.generations): submit / list / one, plus the
    restart-time interrupt sweep (R-18). Listing reads the history index and
    maps every payload to its resource, newest first, optionally filtered."""

    def __init__(self, store: GenerationStore, runner: GenerationRunner):
        self.store, self.runner = store, runner

    async def submit(self, text: str, mode: str, seed: Optional[int] = None,
                     project_title: str = "") -> dict:
        # `project_title` forwards (WB-043's split-brain fix): the runner's
        # payload carries it, so the drawio/build/export mint lands in the
        # interview's OWN project folder. The adapter dropped it once —
        # finalize died mid-stream with a TypeError and left an orphaned
        # definition-only folder (found from Mythwarden's guided flow,
        # 2026-12-16).
        return await self.runner.submit(text, mode, seed, project_title)

    def page_of(self, limit: int = 50, cursor: Optional[str] = None,
                project_id: Optional[str] = None) -> dict:
        items = [resource(p, entry_id) for p, entry_id in self._payloads()]
        if project_id:
            items = [i for i in items if i["project_id"] == project_id]
        # #47.1: by the ids' embedded timestamps, never by id string
        # (an alphabetical sort put "zoo-…" before a newer "apple-…")
        return page(items, limit, cursor,
                                sort_key=lambda it: stamp_key(it["id"]))

    def one(self, gen_id: str) -> Optional[dict]:
        if not _ID.match(gen_id or ""):
            return None
        p = self.store.one(gen_id)
        return resource(p, gen_id) if p else None

    def mark_interrupted(self) -> int:
        """At startup: anything still in flight died with the old process —
        `failed`, stage `interrupted` (R-18). Answers how many were swept."""
        swept = 0
        for p, entry_id in self._payloads():
            if p.get("api_status") in IN_FLIGHT:
                self.store.patch(entry_id, {"api_status": "failed",
                                            "api_stage": "interrupted",
                                            "api_error": "the service restarted mid-generation",
                                            "api_updated_at": _now()})
                swept += 1
        return swept

    def _payloads(self) -> list:
        out = []
        for entry in self.store.all():
            entry_id = entry.get("id", "")
            p = self.store.one(entry_id)
            if p is not None:
                out.append((p, entry_id))
        return out


def _plan_png(project_dir: str, scene: dict) -> Optional[dict]:
    """WB-044: the report's png entry — a deterministic plan snapshot (the
    sketch renderer), because an API generation has no pane export. Best
    effort: a render failure leaves the entry None."""
    try:
        import userdata
        from engine import mapgen

        return {"path": _rel(userdata.save_plan_sketch(
            project_dir, mapgen.render_control_sketch(scene)))}
    except Exception:  # noqa: BLE001 — the report survives without the png
        return None


# ---- the real pipeline (the page's routes, without the session state) --------------
def _rel(path) -> str:
    """A path relative to the user data root (the report's convention, R-16)."""
    import userdata

    try:
        return os.path.relpath(path, userdata.user_root())
    except ValueError:
        return str(path)


def real_steps(intent_mode: bool = True, strict: bool = False) -> Steps:
    """The production `Steps`: `engine.scene_pipeline` for generation, the
    `/api/plan/drawio` core for rendering, `userdata` for saving, the
    `/api/scene/to-builder` + outbox pattern for the Godot build. Heavy imports
    are lazy so importing this module stays cheap."""

    async def generate(text: str, mode: str, seed: Optional[int],
                       hid: str = "", project_title: str = "") -> dict:
        import asyncio

        import scenestate
        from engine.scene_pipeline import generate_scene

        # `description` is a complete scene description — one-shot, no intent
        # stage (R-12); `prompt` runs the configured intent flow. The hid makes
        # build_payload merge into THIS job's record instead of minting a
        # second one (and leaves the page's staging state alone).
        use_intent = intent_mode if mode == "prompt" else False
        result = await asyncio.to_thread(generate_scene, text, seed=seed,
                                         intent_mode=use_intent, strict=strict)
        return scenestate.build_payload(result, text, history_id=hid,
                                        project_title=project_title)

    async def render(scene: dict, title: str) -> dict:
        import math

        import scenestate
        from engine.catalog import apply_catalog
        from engine.drawio import from_drawio, to_drawio
        from models.schema import SceneDescription

        applied, _notes = apply_catalog(scene)
        model = SceneDescription.model_validate(applied)
        resolved = scenestate.resolved_map(model)
        for obj in model.rooms[0].objects:
            r = resolved.get(obj.id)
            if r:
                obj.position.x = r["position"]["x"]
                obj.position.z = r["position"]["z"]
                obj.rotation_deg.y = math.degrees(r["yaw"])   # radians → degrees
        xml = to_drawio(model, title)
        # the page's plan-apply semantics: the pane's XML merged back onto the
        # model — floors, ceilings and shell the builder requires come from
        # this round-trip, not from the raw generation
        merged, _warns = from_drawio(xml, base=model)
        return {"xml": xml, "scene": merged.model_dump()}

    async def save_drawio(project_dir: Optional[str], title: str, xml: str) -> dict:
        from datetime import datetime

        import userdata

        if not project_dir:
            project_dir = userdata.mint_project_dir(title)
        slug = userdata.slugify(title)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = userdata.save_drawio(project_dir, f"{slug}-{stamp}", xml, None)
        return {"project_dir": project_dir, "path": _rel(path)}

    async def save_definition(project_dir: str, title: str, text: str) -> str:
        """The definition snapshot (spec amendment A-2): the input text as the
        project's definition file, restorable into the page's flow. There is
        no interview behind an API generation — a minimal one carries the
        prompt; `intent` stays None."""
        from engine.creator import save_definition
        from models.interview import Interview

        state = Interview(title=title, status="saved")
        path = save_definition(project_dir, state, text, None)
        return _rel(path)

    async def handoff(scene: dict, hid: str) -> dict:
        import scenestate

        inbox = _repo_dir("SCENE_INBOX", "data/scenes_inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        name = (scene or {}).get("name") or "scene"
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "scene"
        target = inbox / f"{slug}.json"
        n = 0
        while target.exists() and n < 20:
            n += 1
            target = inbox / f"{slug}-{n}.json"
        target.write_text(json.dumps(scene, indent=1) + "\n", encoding="utf-8")
        scenestate.mark_built(hid, target.name)
        return {"file": target.name}

    async def await_build(since: float, timeout: float) -> Optional[str]:
        outbox = _repo_dir("SCENE_OUTBOX", "data/scenes_outbox")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if outbox.is_dir():
                dirs = sorted((d for d in outbox.iterdir() if d.is_dir()),
                              key=lambda d: d.stat().st_mtime)
                newer = [d for d in dirs if d.stat().st_mtime > since]
                if newer and (newer[-1] / "scene_001.tscn").exists():
                    return newer[-1].name
            await asyncio.sleep(2.0)
        return None

    async def export(project_dir: str, dirname: str, title: str) -> dict:
        import userdata

        scene_dir = _repo_dir("SCENE_OUTBOX", "data/scenes_outbox") / dirname
        dest = userdata.export_build(project_dir, scene_dir, title)
        return {"path": _rel(dest), "scene_file": "scene_001.tscn"}

    async def file_count(project_dir: str) -> int:
        import userdata

        folder = userdata.user_root() / project_dir
        if not folder.is_dir():
            return 0
        return sum(1 for p in folder.rglob("*") if p.is_file() and not p.is_symlink())

    return Steps(generate=generate, render=render, save_drawio=save_drawio,
                 save_definition=save_definition, handoff=handoff,
                 await_build=await_build, export=export, file_count=file_count)
