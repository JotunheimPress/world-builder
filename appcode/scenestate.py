"""Scene payload assembly + last-scene state (WB-029 slice 4, spec R-15).

Plain server-side module — pytincture's rule: long-lived state stays in the
plain modules the BFF classes import (BFF modules themselves are re-executed
per call and must hold nothing). Shared by the ``/api/generate`` route and the
``bff.generate`` stream so both return identical payload shapes. NOT imported
by any browser module: the appcode archive walk never reaches it (wb.py only
imports ui.* and bff.generate, and bff.generate is a BFF boundary).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Optional

from engine.catalog import apply_catalog
from godot_builder.build import _placement_passes
from models.schema import SceneDescription

log = logging.getLogger(__name__)

# The most recent successfully generated scene (WB-009 beta convenience:
# lets the UI re-fetch after a reload instead of regenerating). Not persisted.
LAST: dict | None = None


def generation_meta(gen) -> dict:
    """Compact per-attempt metadata for the UI (no raw text — it's huge)."""
    return {
        "stage": gen.stage,
        "attempt": gen.attempt,
        "seed": gen.seed,
        "latency_ms": gen.latency_ms,
        "truncated": gen.truncated,
        "grammar_hash": gen.grammar_hash[:12],
    }


def resolved_map(scene: SceneDescription) -> dict:
    """WB-026 R-1: resolved transforms via the builder's own placement
    pipeline (single source of truth for the plan view — D-1). Degrades to
    an empty map on resolver errors: the plan view falls back to manifest
    transforms and the build path is unaffected."""
    try:
        derived, _spawn = _placement_passes(scene)
    except Exception:  # noqa: BLE001 — plan view degrades, never the request
        return {}
    return {
        oid: {
            "position": {"x": t[0][0], "y": t[0][1], "z": t[0][2]},
            "yaw": t[1][1],
            "warnings": list(t[2]),
        }
        for oid, t in derived.items()
    }


def build_payload(result, prompt: str,
                  project_title: str = "", history_id: str = "") -> dict:
    """Assemble the generation response: catalog apply + resolved map + meta.

    ``result`` is an ``engine.scene_pipeline.SceneResult``. The catalog
    applies at generation too (WB-025 D-3): the UI edits from already-filled
    values; idempotent re-application happens on review/to-builder.

    WB-042: with ``history_id`` the caller already owns its history record
    (the API job's R-12 stub) — the payload merges into THAT record instead
    of minting a second one, and the page's staging state (``LAST``) is left
    alone: an API generation must not clobber a scene the user has staged
    in the page."""
    scene = result.scene.model_dump()
    scene, catalog_notes = apply_catalog(scene)
    try:
        resolved = resolved_map(SceneDescription.model_validate(scene))
    except Exception:  # noqa: BLE001 — plan view degrades gracefully
        resolved = {}
    payload = {
        "ok": True,
        "prompt": prompt,
        "scene": scene,
        "repaired": result.repaired,
        "generations": [generation_meta(g) for g in result.generations],
        "catalog_notes": catalog_notes,
        "solver_warnings": list(getattr(result, "solver_warnings", None) or []),
        "needs_placement": list(getattr(result, "needs_placement", None) or []),
        "resolved": resolved,
        "claim_notes": list(getattr(result, "claim_notes", None) or []),
        "claim_findings": list(getattr(result, "claim_findings", None) or []),
        # R-7c: the project title travels with the generation — the History
        # row and the lineage name from it (fill-if-empty at review still
        # applies downstream)
        "project_title": (project_title or "").strip(),
    }
    if history_id:
        update_generated(history_id, **payload)
        payload["history_id"] = history_id
    else:
        hid = record_generated(payload)
        if hid:
            payload["history_id"] = hid
        global LAST
        LAST = dict(payload)
    return payload


def record_last(payload: dict) -> None:
    """Keep ``/api/scene/last`` in sync when a caller assembles elsewhere."""
    global LAST
    LAST = dict(payload)


# --------------------------------------------------------------------------
# WB-031 R-3: scene history. Every successful generation records its full
# payload to data/scenes_generated/ (newest kept: RETENTION). The History
# screen lists and restores these payloads.
# --------------------------------------------------------------------------

GENERATED_DIRNAME = "scenes_generated"
RETENTION = 50
_HISTORY_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,119}$")


def _generated_dir() -> Path:
    import os

    root = Path(__file__).resolve().parent.parent
    return Path(os.environ.get("SCENE_GENERATED")
                or (root / "data" / GENERATED_DIRNAME))


def _scene_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "scene").lower()).strip("-") or "scene"


def _atomic_write(path, text: str) -> None:
    """WB-047 #45.7: temp file + os.replace — a concurrent reader (the
    orphan/lineage checks) can no longer see a half-written index entry."""
    import os

    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def record_generated(payload: dict) -> str:
    """Persist one generation payload; returns its history id. Prunes the
    oldest beyond RETENTION. Never raises into the caller's flow."""
    try:
        gdir = _generated_dir()
        gdir.mkdir(parents=True, exist_ok=True)
        name = ((payload.get("scene") or {}).get("name")) or "scene"
        ts = time.strftime("%Y%m%d-%H%M%S")
        hid = f"{_scene_slug(name)}-{ts}"
        path = gdir / f"{hid}.json"
        n = 0
        while path.exists() and n < 20:  # clock collisions: disambiguate
            n += 1
            path = gdir / f"{hid}-{n}.json"
        hid = path.stem
        _atomic_write(path, json.dumps(payload, indent=1) + "\n")
        _prune(gdir)
        return hid
    except Exception as e:  # noqa: BLE001 - history must never break generation
        log.warning("record_generated failed: %r", e)
        return ""


def list_generated() -> list[dict]:
    """Newest-first history index: {id, name, timestamp, prompt}."""
    items = []
    try:
        gdir = _generated_dir()
        files = sorted(gdir.glob("*.json"), key=lambda f: f.stat().st_mtime,
                       reverse=True)
        for f in files[:RETENTION]:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - skip unreadable entries
                continue
            scene = d.get("scene") or {}
            items.append({
                "id": f.stem,
                "name": scene.get("name", "Untitled scene"),
                "project_title": d.get("project_title") or "",
                "project_dir": d.get("project_dir") or "",
                "timestamp": f.stem.rsplit("-", 1)[-1],
                "prompt": (d.get("prompt") or "")[:120],
                "built": d.get("built") or "",
            })
    except Exception as e:  # noqa: BLE001
        log.warning("list_generated failed: %r", e)
    return items


def load_generated(history_id: str) -> Optional[dict]:
    """One history payload by id, or None (bad id / missing / unreadable)."""
    if not _HISTORY_ID.match(history_id or ""):
        return None
    try:
        path = _generated_dir() / f"{history_id}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log.warning("load_generated failed: %r", e)
        return None


def update_generated(history_id: str, **fields) -> bool:
    """Patch stored fields on one history payload (WB-035: project_title
    travels with the lineage so restores keep the user's Title). Returns
    False on bad id / missing / unreadable — never raises into the flow."""
    if not _HISTORY_ID.match(history_id or ""):
        return False
    try:
        path = _generated_dir() / f"{history_id}.json"
        if not path.is_file():
            return False
        d = json.loads(path.read_text(encoding="utf-8"))
        d.update(fields)
        _atomic_write(path, json.dumps(d, indent=1) + "\n")
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("update_generated failed: %r", e)
        return False


def mark_built(history_id: str, built_path: str) -> bool:
    """Record where the builder wrote this scene (the history row's
    'built' field, shown when the row is expanded). Never raises."""
    if not _HISTORY_ID.match(history_id or ""):
        return False
    try:
        path = _generated_dir() / f"{history_id}.json"
        if not path.is_file():
            return False
        d = json.loads(path.read_text(encoding="utf-8"))
        d["built"] = built_path
        _atomic_write(path, json.dumps(d, indent=1) + "\n")
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("mark_built failed: %r", e)
        return False


def delete_generated(history_id: str) -> bool:
    return _delete_generated(history_id)


def _delete_generated(history_id: str) -> bool:
    """Remove one history entry. Bad id / missing file -> False."""
    if not _HISTORY_ID.match(history_id or ""):
        return False
    try:
        path = _generated_dir() / f"{history_id}.json"
        if not path.is_file():
            return False
        path.unlink()
        return True
    except OSError as e:
        log.warning("delete_generated failed: %r", e)
        return False
    finally:
        # WB-047 #45.6: the staged lineage points at the deleted row —
        # keeping it made plan_save recreate the folder as an orphan
        global LAST
        if LAST and LAST.get("history_id") == history_id:
            LAST = None


def delete_generated_and_folder(history_id: str) -> dict:
    """WB-041 phase 2 (R-P2.2): the History-row delete. The index entry
    always goes; the project folder goes with it when no other row
    references it and no live interview lives there. Answers exactly what
    happened, so the page's confirm can be told the truth."""
    rec = load_generated(history_id)
    if rec is None:
        return {"ok": False, "error": "history entry not found"}
    if not _delete_generated(history_id):
        return {"ok": False, "error": "history entry not found"}
    out: dict = {"ok": True, "deleted": history_id, "folder_removed": False,
                 "files": 0}
    project = rec.get("project_dir") or ""
    if not project:
        return out
    if any((r.get("project_dir") or "") == project for r in list_generated()):
        return out                      # the lineage continues: the folder stays
    try:
        import shutil

        import userdata
        folder = userdata.project_path(project)
        if not folder.is_dir():
            return out
        if (folder / "interview.json").exists():
            # the same rule as the file explorer's orphan-cleanup door
            # (files.py, owner live pass 2026-12-13): only a LIVE interview
            # (asking/offered) keeps the folder — a finalized (saved) one is
            # the scene's own history and goes with it. Without this, a
            # cross-app delete (Mythwarden's) left a definition-only orphan.
            try:
                from engine import creator as _creator_mod

                st = _creator_mod.load_state(project)
            except Exception:  # noqa: BLE001 — unreadable = deletable
                st = None
            if st is not None and st.status != "saved":
                out["note"] = ("the project's live interview kept the folder — "
                               "start over or delete it from the file explorer")
                return out
        files = sum(1 for p in folder.rglob("*")
                    if p.is_file() and not p.is_symlink())
        shutil.rmtree(folder)
        out.update(folder_removed=True, files=files, folder=project)
    except Exception as e:  # noqa: BLE001 - the record is already gone; say why
        out["note"] = f"the project folder could not be removed: {e}"
    return out


def clear_generated() -> int:
    """Remove every history entry; returns how many were deleted."""
    n = 0
    try:
        for f in _generated_dir().glob("*.json"):
            try:
                f.unlink()
                n += 1
            except OSError:
                pass
    except Exception as e:  # noqa: BLE001
        log.warning("clear_generated failed: %r", e)
    return n


def _prune(gdir) -> None:
    files = sorted(gdir.glob("*.json"), key=lambda f: f.stat().st_mtime,
                   reverse=True)
    for f in files[RETENTION:]:
        try:
            f.unlink()
        except OSError:
            pass



