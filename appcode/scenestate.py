"""Scene payload assembly + last-scene state (WB-029 slice 4, spec R-15).

Plain server-side module — pytincture's rule: long-lived state stays in the
plain modules the BFF classes import (BFF modules themselves are re-executed
per call and must hold nothing). Shared by the ``/api/generate`` route and the
``bff.generate`` stream so both return identical payload shapes. NOT imported
by any browser module: the appcode archive walk never reaches it (wb.py only
imports ui.* and bff.generate, and bff.generate is a BFF boundary).
"""
from __future__ import annotations

from engine.catalog import apply_catalog
from godot_builder.build import _placement_passes
from models.schema import SceneDescription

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


def build_payload(result, prompt: str) -> dict:
    """Assemble the generation response: catalog apply + resolved map + meta.

    ``result`` is an ``engine.scene_pipeline.SceneResult``. The catalog
    applies at generation too (WB-025 D-3): the UI edits from already-filled
    values; idempotent re-application happens on review/to-builder."""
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
    }
    global LAST
    LAST = dict(payload)
    return payload


def record_last(payload: dict) -> None:
    """Keep ``/api/scene/last`` in sync when a caller assembles elsewhere."""
    global LAST
    LAST = dict(payload)
