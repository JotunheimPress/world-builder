#!/usr/bin/env python3
"""World Builder — ASGI entrypoint (WB-009, spec §3). pytincture + wapyt.

    python service.py            # what dev runs; container later per stack-ui

The page is Python in the browser (``appcode/wb.py``, Pyodide + wapyt). It
talks to the server through BFF modules for request/response (WB-008's
``engine/scene_pipeline`` is the first target) and plain GET streams will
follow for generation progress when WB-018 lands.

Loopback-only by default (spec D-4: ``WB_HOST``/``WB_PORT``, 127.0.0.1:7880;
intent mode is the default — ``WB_INTENT_MODE=0`` selects the v1 one-shot path)
— the beta exposes nothing to the LAN; pytincture refuses a BFF write that
is not same-origin ``application/json``.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
APPCODE = HERE / "appcode"
# Browser modules import engine.* / models.* through BFF modules loaded from
# appcode; make the repo root importable so BFF and server routes share ONE
# engine package (same invariant as stack-ui's services package).
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(APPCODE))

from fastapi.staticfiles import StaticFiles  # noqa: E402
from pytincture import PytinctureConfig, create_app  # noqa: E402
from engine.catalog import apply_catalog, catalog_api  # noqa: E402
from engine.drawio import from_drawio, to_drawio  # noqa: E402  (WB-035)
import userdata  # noqa: E402  (WB-035: ~/jotunheimPress user data root)
from engine.llm import DEFAULT_BASE_URL as KOBOLD_URL  # noqa: E402
from engine import fortuna_review  # noqa: E402
from engine.scene_pipeline import SceneGenError, generate_scene  # noqa: E402
from godot_builder.build import _placement_passes  # noqa: E402
from models.schema import SceneDescription  # noqa: E402
from pydantic import ValidationError  # noqa: E402

APPLICATION = "wb"
HOST = os.environ.get("WB_HOST", "127.0.0.1")
PORT = int(os.environ.get("WB_PORT", "7880"))
# WB-027 Phase 2 (spec D-1/R-6): two-stage intent+solve path, off by default
# WB-027: intent mode is the tested default — two-stage intent+solver.
# Set WB_INTENT_MODE=0 explicitly for v1 one-shot runs (the A/B fallback).
INTENT_MODE = os.environ.get("WB_INTENT_MODE", "1") != "0"

# Payload assembly + last-scene state live in appcode/scenestate.py (WB-029
# slice 4 R-15): shared by /api/generate and the bff.generate stream so both
# return identical shapes.
import scenestate  # noqa: E402  (appcode is on sys.path above)


def _start_builder_watch() -> None:
    """WB-031 (user feedback 2026-11-22): run the WB-010 inbox watcher
    in-process. In the container NOTHING consumed ``data/scenes_inbox`` —
    the CLI watcher (``python -m godot_builder watch``) was never started —
    so every Build reported "no .tscn within 15 s" and scenes piled up
    un-built in the inbox. Gated behind ``WB_BUILDER_WATCH=1`` (set in the
    Containerfile) so unit tests and a bare dev ``python service.py`` keep
    their explicit watcher flow unchanged."""
    if os.environ.get("WB_BUILDER_WATCH", "0") != "1":
        return
    import threading
    import time as _time

    from godot_builder.watch import FAILED_DIR, POLL_SECONDS, watch_inbox

    def _loop() -> None:
        log = logging.getLogger("wb.builder_watch")
        inbox = Path(os.environ.get("SCENE_INBOX", "data/scenes_inbox"))
        outbox = Path(os.environ.get("SCENE_OUTBOX", "data/scenes_outbox"))
        # WB-021 harness sync only where it is explicitly configured — the
        # container default (~/scene_check under $HOME=/root) is write-only noise.
        check = os.environ.get("SCENE_CHECK_DIR")
        while True:
            try:
                log.info("builder watcher: polling %s", inbox)
                watch_inbox(
                    inbox, outbox, FAILED_DIR, POLL_SECONDS,
                    sync_dir=Path(check) if check else None,
                )
            except Exception as exc:  # noqa: BLE001 — never take the service down
                log.warning("builder watcher crashed: %r — restarting in 5 s", exc)
                _time.sleep(5.0)

    threading.Thread(target=_loop, name="wb-builder-watch", daemon=True).start()


def build_app():
    _start_builder_watch()
    application = create_app(
        PytinctureConfig(
            modules_path=str(APPCODE),
            default_application=APPLICATION,
            cookie_namespace="wb",
        )
    )

    # Same-origin stylesheet for the theme variables (WB-029 R-12); pytincture's
    # CSP allows styles from 'self'. No-cache revalidation so a rebuild's CSS
    # shows up on the next load (stack-ui's middleware pattern).
    # WB-035 D-1: the vendored drawio webapp is mounted BEFORE the /static
    # catch-all. In the container the webapp lives at appcode/static/drawio
    # (copied from the lib/drawio submodule at build time, so the /static
    # mount serves it); in a dev checkout the submodule path is mounted
    # directly when present. Either way: same-origin, no cloud (A-4).
    _drawio_src = HERE / "lib" / "drawio" / "src" / "main" / "webapp"
    if _drawio_src.is_dir():
        application.mount(
            "/static/drawio",
            StaticFiles(directory=str(_drawio_src)), name="drawio")
    application.mount("/static", StaticFiles(directory=str(APPCODE / "static")),
                      name="static")

    @application.middleware("http")
    async def revalidate_static(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/static/drawio"):
            # WB-035 R-2.2: the drawio webapp is embedded SAME-ORIGIN in the
            # plan pane, but pytincture's global CSP carries
            # `frame-ancestors 'none'` — which forbids framing even from
            # our own origin (caught live in LibreWolf, 2026-12-03). The
            # pane's pages get their own policy: frameable by us only,
            # with the inline/eval/blob headroom the editor needs.
            response.headers["Content-Security-Policy"] = (
                "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; "
                "frame-ancestors 'self'"
            )
            if "x-frame-options" in response.headers:
                del response.headers["x-frame-options"]
        elif request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @application.get("/api/health")
    def health():
        # Spec A-1: report KoboldCPP reachability TRUTHFULLY (WB-020: the GPU
        # may legitimately be in game/Blender mode — say so, don't fake ok).
        # Sync handler: FastAPI threadpool absorbs the 2 s probe.
        kobold_ok = False
        try:
            with urllib.request.urlopen(f"{KOBOLD_URL}/api/v1/model", timeout=2) as r:
                kobold_ok = r.status == 200
        except Exception:
            kobold_ok = False
        try:
            version = (HERE / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            version = ""
        return {"ok": True, "kobold_ok": kobold_ok, "kobold_url": KOBOLD_URL,
                "version": version}

    @application.post("/api/generate")
    def generate(body: dict):
        """prompt -> engine.scene_pipeline -> scene JSON.

        Sync handler on purpose: FastAPI runs it in its threadpool, so the
        30-60 s LLM call never blocks the event loop serving the UI.
        """
        prompt = (body or {}).get("prompt", "").strip()
        seed = (body or {}).get("seed")
        strict = (body or {}).get("interpretation") == "strict"
        if not prompt:
            return {"ok": False, "error": "empty prompt"}
        try:
            result = generate_scene(prompt, seed=seed, intent_mode=INTENT_MODE,
                                    strict=strict)
        except SceneGenError as e:
            return {"ok": False, "error": str(e)}
        return scenestate.build_payload(result, prompt)

    @application.get("/api/scene/last")
    def last_scene():
        return {"ok": scenestate.LAST is not None, **(scenestate.LAST or {})}

    @application.get("/api/catalog")
    def catalog():
        """WB-025 R-4: type vocabulary + per-type defaults for the UI's
        manifest editor (add-object prefill, edit hints)."""
        return {"ok": True, "types": catalog_api()}

    @application.post("/api/scene/review")
    def review(body: dict):
        """WB-025 R-4: validate + catalog-apply an edited scene (the UI's
        manifest-edit loop calls this after every change).

        Precedence is user > catalog > LLM: the edited JSON is validated
        through the schema, then `apply_catalog` fills only-absent optional
        fields and corrects invariant violations; the result re-validates
        before returning. `issues` carries schema errors, `notes` carries
        catalog fills/corrections — both surface in the UI's live
        "will build" state.
        """
        scene = (body or {}).get("scene")
        if not isinstance(scene, dict):
            return {"ok": False, "error": "missing scene payload"}
        try:
            SceneDescription.model_validate(scene)
        except ValidationError as e:
            return {
                "ok": False,
                "error": "schema validation failed",
                "issues": _pydantic_issues(e),
            }
        applied, notes = apply_catalog(scene)
        try:
            applied_model = SceneDescription.model_validate(applied)
        except ValidationError as e:  # defensive: catalog never breaks a valid scene
            return {
                "ok": False,
                "error": "post-catalog validation failed",
                "issues": _pydantic_issues(e),
            }
        # WB-035: the user's Title travels with the staging payload (it is
        # workspace identity — the project folder name — not scene content) —
        # and with the lineage's history record, so restores keep it.
        title = (body or {}).get("project_title")
        if isinstance(title, str) and title.strip() \
                and scenestate.LAST is not None:
            existing = (scenestate.LAST.get("project_title") or "").strip()
            if not existing:
                # fill-if-empty (R-7 of the identity design): a lineage's
                # title is mint-once — a DIFFERENT incoming title (a stale
                # client field from another lineage) must never overwrite it
                scenestate.LAST["project_title"] = title.strip()
                hid = scenestate.LAST.get("history_id")
                if hid:
                    scenestate.update_generated(hid, project_title=title.strip())
        return {
            "ok": True,
            "scene": applied,
            "notes": notes,
            "issues": [],
            "resolved": scenestate.resolved_map(applied_model),
        }

    @application.get("/api/scene/history")
    def scene_history():
        """WB-031 R-3: past generations, newest first (History screen)."""
        return {"ok": True, "items": scenestate.list_generated()}

    @application.get("/api/scene/history/{history_id}")
    def scene_history_item(history_id: str):
        payload = scenestate.load_generated(history_id)
        if payload is None:
            return {"ok": False, "error": "history entry not found"}
        # WB-035: restoring makes this THE staging lineage — hydrate LAST so
        # review/save/export persist project identity (project_title/
        # project_dir) into this record. Without this, any container
        # restart between generation and Accept left the lineage nameless
        # and every save minted a duplicate project folder.
        scenestate.LAST = dict(payload)
        scenestate.LAST["history_id"] = history_id
        # WB-036 follow: independently placed chairs associate with the
        # nearest table so restored scenes group in the drawio pane too
        # (deterministic re-derivation; the stored record is untouched).
        try:
            from engine.solver import associate_furniture_sets
            from engine.rules import get_rules
            for room in (payload.get("scene") or {}).get("rooms") or []:
                associate_furniture_sets(room.get("objects") or [],
                                         get_rules().records)
        except Exception as e:  # noqa: BLE001 — enrichment is best-effort
            logging.getLogger(__name__).warning(
                "restore association pass failed: %r", e)
        return {"ok": True, **payload}

    @application.delete("/api/scene/history/{history_id}")
    def scene_history_delete(history_id: str):
        """WB-031 R-3 (user feedback): per-row delete on the History screen.
        WB-041 phase 2 (R-P2.2): the project folder chains when this was the
        last row referencing it (and no live interview lives there) — the
        answer says exactly what was removed."""
        return scenestate.delete_generated_and_folder(history_id)

    @application.delete("/api/scene/history/")
    def scene_history_delete_empty():
        """WB-035 live fix: FastAPI's trailing-slash redirect turned
        ``DELETE /api/scene/history/`` (an empty per-row id) into a 307 to
        the delete-ALL route — one stray click wiped the History. Refuse
        the empty-id form explicitly instead of redirecting."""
        return {"ok": False, "error": "missing history id"}

    @application.delete("/api/scene/history")
    def scene_history_clear():
        """WB-031 R-3 (user feedback): delete-all button on the History screen."""
        return {"ok": True, "deleted": scenestate.clear_generated()}

    @application.get("/api/scene/files/raw")
    def scene_files_raw(path: str):
        """WB-041 phase 2 (R-P2.3): image bytes for the file explorer's
        preview and tree thumbnails - same-origin, traversal-guarded,
        capped, never cached."""
        from fastapi.responses import JSONResponse, Response

        try:
            target = userdata.safe_rel_path(path)
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, 400)
        content_types = {".png": "image/png", ".jpg": "image/jpeg",
                         ".jpeg": "image/jpeg", ".webp": "image/webp",
                         ".gif": "image/gif"}
        ctype = content_types.get(target.suffix.lower())
        if ctype is None or not target.is_file():
            return JSONResponse(
                {"ok": False, "error": "not a previewable image"}, 415)
        # WB-047 #45.8: the size gate runs BEFORE the read (the cap used to
        # read the whole file first, so a huge file was fully loaded to be
        # told it was too big)
        if target.stat().st_size > 8 * 1024 * 1024:
            return JSONResponse(
                {"ok": False, "error": "image too large to preview"}, 413)
        data = target.read_bytes()
        return Response(data, media_type=ctype,
                        headers={"Cache-Control": "no-store"})

    @application.post("/api/scene/second-opinion")
    def second_opinion(body: dict):
        """WB-029 slice 5: Fortuna second opinions on the staging scene.

        Graceful by contract: Fortuna down/slow/erroring returns a skip, never
        a failure — generation and review never wait on this endpoint beyond
        the client's own timeouts."""
        scene = (body or {}).get("scene")
        if not isinstance(scene, dict):
            return {"ok": False, "error": "missing scene payload"}
        return fortuna_review.review_scene(scene)

    @application.post("/api/plan/drawio")
    def plan_drawio(body: dict):
        """WB-035 R-2: render the resolved staging scene as ``.drawio`` XML
        for the vendored plan pane (D-1: same-origin, no cloud embed).

        Same validation precedence as /api/scene/review (schema ->
        catalog -> re-validate), then the builder's resolved transforms
        (R-1.9 — the pane never renders raw generation output; the
        placement passes apply before rendering) are written onto the
        scene so the pane and the builder agree by construction.
        ``unassigned`` lists object ids with no catalog type (R-1.5
        addendum: the pane highlights them; the R-6.2 audit owns them).
        The serializer runs server-side on purpose: appcode must not
        import engine modules in the Pyodide runtime (spec-wb-031 c282187).
        """
        scene = (body or {}).get("scene")
        if not isinstance(scene, dict):
            return {"ok": False, "error": "missing scene payload"}
        try:
            SceneDescription.model_validate(scene)
        except ValidationError as e:
            return {
                "ok": False,
                "error": "schema validation failed",
                "issues": _pydantic_issues(e),
            }
        applied, _notes = apply_catalog(scene)
        try:
            model = SceneDescription.model_validate(applied)
        except ValidationError as e:  # defensive: catalog never breaks valid
            return {
                "ok": False,
                "error": "post-catalog validation failed",
                "issues": _pydantic_issues(e),
            }
        resolved = scenestate.resolved_map(model)
        for obj in model.rooms[0].objects:
            r = resolved.get(obj.id)
            if r:
                obj.position.x = r["position"]["x"]
                obj.position.z = r["position"]["z"]
                # the resolver's yaw is RADIANS (godot_builder converts for
                # Godot); the serializer wants degrees — writing radians into
                # a degrees field rendered wall objects perpendicular
                # (caught live by the owner, 2026-12-03).
                obj.rotation_deg.y = math.degrees(r["yaw"])
        return {
            "ok": True,
            "xml": to_drawio(model, (body or {}).get("project_title") or ""),
            "unassigned": [o.id for o in model.rooms[0].objects
                           if o.type is None],
        }

    @application.post("/api/plan/apply")
    def plan_apply(body: dict):
        """WB-035 R-2.4: merge pane-edited ``.drawio`` XML onto the staging
        scene (R-3.1 merge semantics). All-or-nothing: any validation
        failure returns the explicit error list and leaves the staging
        scene untouched (WB-008 B-4 — no silent corruption)."""
        xml = (body or {}).get("xml")
        scene = (body or {}).get("scene")
        if not isinstance(xml, str) or not xml.strip():
            return {"ok": False, "error": "missing drawio xml"}
        if not isinstance(scene, dict):
            return {"ok": False, "error": "missing scene payload"}
        try:
            base = SceneDescription.model_validate(scene)
        except ValidationError as e:
            return {
                "ok": False,
                "error": "schema validation failed",
                "issues": _pydantic_issues(e),
            }
        try:
            merged, warns = from_drawio(xml, base=base)
        except (ValueError, ET.ParseError) as e:
            return {"ok": False, "error": f"drawio parse failed: {e}"}
        try:
            merged_model = SceneDescription.model_validate(merged.model_dump())
        except ValidationError as e:
            return {
                "ok": False,
                "error": "post-merge validation failed",
                "issues": _pydantic_issues(e),
            }
        return {
            "ok": True,
            "scene": merged_model.model_dump(),
            "warnings": [
                {"code": w.code, "id": w.id, "message": w.message}
                for w in warns
            ],
        }

    @application.post("/api/plan/save")
    def plan_save(body: dict):
        """WB-035: persist the pane's map into the user data root
        (``~/jotunheimPress/world-builder/<project>/drawio/``) — the
        last-applied pane XML plus the Accept-time PNG export. Project
        folders mint once per scene lineage (design note:
        design-user-data-root.md) and are reused afterwards."""
        scene = (body or {}).get("scene")
        xml = (body or {}).get("xml")
        png_uri = (body or {}).get("png")
        title = (body or {}).get("project_title") or ""
        if not isinstance(scene, dict):
            return {"ok": False, "error": "missing scene payload"}
        if not isinstance(xml, str) or not xml.strip():
            return {"ok": False, "error": "missing drawio xml"}
        try:
            SceneDescription.model_validate(scene)
        except ValidationError as e:
            return {
                "ok": False,
                "error": "schema validation failed",
                "issues": _pydantic_issues(e),
            }
        # Identity comes from the STAGED lineage only (generation/restore
        # hydrate LAST). No cross-lineage fallback here: borrowing the
        # newest project's folder misfiled a whole new scene (owner-caught
        # on The Wizard's Study). The Title-slug reuse in mint_project_dir
        # keeps folders stable where identity is genuinely lost.
        project_dir = (scenestate.LAST or {}).get("project_dir")
        source = "LAST"
        if not project_dir:
            project_dir = userdata.mint_project_dir(
                title or scene.get("name") or "")
            source = "minted"
        if scenestate.LAST is not None:
            scenestate.LAST["project_dir"] = project_dir
        logging.getLogger(__name__).info(
            "plan_save: hid=%r title=%r project_dir=%r (%s)",
            (scenestate.LAST or {}).get("history_id"), title, project_dir,
            source)
        if title and scenestate.LAST is not None:
            existing = (scenestate.LAST.get("project_title") or "").strip()
            if not existing:
                # fill-if-empty: a lineage's title is mint-once — never
                # overwrite with another lineage's stale client title
                scenestate.LAST["project_title"] = title
                # the Title travels with the lineage: patch the history record
                # so later restores keep the user's project folder identity
                hid = scenestate.LAST.get("history_id")
                if hid:
                    scenestate.update_generated(hid, project_title=title,
                                                project_dir=project_dir)
        png = None
        if isinstance(png_uri, str) \
                and png_uri.startswith("data:image/png;base64,"):
            import base64
            png = base64.b64decode(png_uri.split(",", 1)[1])
        slug = userdata.slugify(title or scene.get("name") or "scene")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            path = userdata.save_drawio(project_dir, f"{slug}-{stamp}",
                                        xml, png)
        except OSError as e:
            return {"ok": False, "error": f"user data root write failed: {e}"}
        return {"ok": True, "project_dir": project_dir, "file": path.name}

    @application.get("/api/plan/png")
    def plan_png():
        """The Accept-time PNG export **of the staged lineage** — LAST's
        project_dir only, no newest-project fallback: after a fresh
        generation (or a bare refresh with nothing staged) the previous
        project's map must not bleed onto the Confirm page (owner-caught:
        the stale PNG survived a hard refresh)."""
        from fastapi.responses import Response

        project_dir = (scenestate.LAST or {}).get("project_dir")
        data = userdata.newest_png(project_dir) if project_dir else None
        if not data:
            return Response(status_code=404)
        return Response(content=data, media_type="image/png")

    @application.post("/api/project/export")
    def project_export(body: dict):
        """WB-035: export a BUILT scene (an outbox dir) into the user data
        root — the project's godot/ folder gets the WB-010 template
        scaffolding on first use and ``scenes/<build-id>/`` per build."""
        dirname = (body or {}).get("dir")
        if not isinstance(dirname, str) \
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,119}", dirname):
            return {"ok": False, "error": "missing or invalid scene dir"}
        scene_dir = _outbox_dir() / dirname
        if not scene_dir.is_dir():
            return {"ok": False, "error": "built scene not found in outbox"}
        # staged-lineage identity only (see plan_save — no cross-lineage
        # fallback); the client passes the Title for slug reuse
        project_dir = (scenestate.LAST or {}).get("project_dir")
        if not project_dir:
            name = ""
            scene_json = scene_dir / "scene.json"
            if scene_json.is_file():
                try:
                    name = (json.loads(scene_json.read_text(encoding="utf-8"))
                            .get("name") or "")
                except Exception:  # noqa: BLE001 — naming fallback below
                    name = ""
            project_dir = userdata.mint_project_dir(
                (body or {}).get("project_title")
                or (scenestate.LAST or {}).get("project_title") or name)
            if scenestate.LAST is not None:
                scenestate.LAST["project_dir"] = project_dir
        try:
            dest = userdata.export_build(
                project_dir, scene_dir,
                (body or {}).get("project_title")
                or (scenestate.LAST or {}).get("project_title") or "")
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "project_dir": project_dir, "path": str(dest)}

    @application.post("/api/scene/to-builder")
    def to_builder(body: dict | None = None):
        """WB-009 Step C / WB-010 handoff (the first BFF file write).

        WB-025 R-4: an optional ``{"scene": {...}}`` body carries the USER-
        EDITED scene from the manifest editor — validated, catalog-applied,
        re-validated, written to the inbox, and adopted as LAST so outbox
        naming/polling stays consistent. An empty body keeps the legacy
        behavior (write the last generated scene unchanged).
        """
        if body and isinstance(body.get("scene"), dict):
            try:
                SceneDescription.model_validate(body["scene"])
            except ValidationError as e:
                return {
                    "ok": False,
                    "error": "schema validation failed",
                    "issues": _pydantic_issues(e),
                }
            applied, _notes = apply_catalog(body["scene"])
            try:
                SceneDescription.model_validate(applied)
            except ValidationError as e:
                return {
                    "ok": False,
                    "error": "post-catalog validation failed",
                    "issues": _pydantic_issues(e),
                }
            if scenestate.LAST is not None:
                scenestate.LAST["scene"] = applied
            else:
                scenestate.record_last({
                    "prompt": "",
                    "scene": applied,
                    "repaired": False,
                    "generations": [],
                })
        if scenestate.LAST is None:
            return {"ok": False, "error": "no generated scene to hand off"}
        inbox = _inbox_dir()
        inbox.mkdir(parents=True, exist_ok=True)
        name = (scenestate.LAST.get("scene") or {}).get("name") or "scene"
        target = inbox / f"{_scene_slug(name)}.json"
        if target.exists():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            target = inbox / f"{_scene_slug(name)}-{stamp}.json"
        target.write_text(
            json.dumps(scenestate.LAST["scene"], indent=2) + "\n", encoding="utf-8"
        )
        # WB-031 (user feedback): if the handoff came from a history restore,
        # record where the builder wrote the scene — the History row shows it.
        hid = (body or {}).get("history_id") if body else None
        if isinstance(hid, str):
            scenestate.mark_built(hid, target.name)
        return {"ok": True, "file": target.name, "inbox": str(inbox)}

    @application.get("/api/scene/outbox")
    def outbox_status(after_mtime: float | None = None):
        """Build status for the UI's sent->built poll (Step C).

        Reports the newest scene dir under SCENE_OUTBOX (same env contract
        as the WB-010 CLI), newest by directory mtime (the build writes
        files into it, so mtime == build time regardless of slug).
        """
        outbox = _outbox_dir()
        dirs = (
            sorted((d for d in outbox.glob("*") if d.is_dir()), key=lambda d: d.stat().st_mtime)
            if outbox.exists()
            else []
        )
        if not dirs:
            return {"ok": True, "scene_id": None, "tscn": False}
        newest = dirs[-1]
        # WB-036 fix: an optional after_mtime lets the UI's build poll ignore
        # STALE builds — the old code matched any same-slug dir with a tscn,
        # so a previous build of the same scene name was reported as the new
        # one ("built: study-20261204-223138" for a fresh Build).
        if after_mtime is not None:
            newer = [d for d in dirs if d.stat().st_mtime > after_mtime]
            newest = newer[-1] if newer else None
        return {
            "ok": True,
            "scene_id": newest.name if newest else None,
            "tscn": bool(newest and (newest / "scene_001.tscn").exists()),
            "dir": str(newest) if newest else None,
            "mtime": newest.stat().st_mtime if newest else None,
        }

    # WB-042: the /api/v1 router for cross-app callers (design-wb-042-api.md).
    # The page and its BFF modules are untouched; the API rides the same app.
    from engine import apiauth
    from engine.api import build_router
    from engine.api import install as install_problem_handlers

    _api_deps = apiauth.default_deps()
    if _api_deps.generations is not None:
        # R-18: a process restart leaves nothing running — sweep the in-flight
        # generations to `failed`/`interrupted` before any caller can ask.
        _api_deps.generations.mark_interrupted()
    _api_router = build_router(_api_deps)
    application.include_router(_api_router)
    install_problem_handlers(application)

    return application


def _inbox_dir() -> Path:
    """Builder inbox location — same SCENE_INBOX contract as the WB-010 CLI."""
    return Path(os.environ.get("SCENE_INBOX", str(HERE / "data" / "scenes_inbox")))


def _outbox_dir() -> Path:
    """Builder output root — same SCENE_OUTBOX contract as the WB-010 CLI."""
    return Path(os.environ.get("SCENE_OUTBOX", str(HERE / "data" / "scenes_outbox")))


def _scene_slug(name: str) -> str:
    """``<name-slug>`` matching godot_builder.build.make_scene_id's slug rule."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "scene"


def _pydantic_issues(exc: ValidationError) -> list[str]:
    """Compact per-error strings for the UI (WB-025 review/to-builder)."""
    return [
        f"{'.'.join(str(loc) for loc in err['loc'])}: {err['msg']}"
        for err in exc.errors()
    ]


app = build_app()


if __name__ == "__main__":
    import uvicorn

    print(f"World Builder UI on http://{'127.0.0.1' if HOST in ('0.0.0.0', 'localhost') else HOST}:{PORT}/",
          flush=True)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
