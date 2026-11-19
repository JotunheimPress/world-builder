"""Object-type catalog (WB-025 phase 1, spec R-1/R-2).

A plain-Python registry of known object types with per-type defaults and
canonical mesh-axis conventions, plus the pure ``apply_catalog`` pass that
enforces the precedence chain **user > catalog > LLM**:

* a recognized ``type`` with an ABSENT schema-optional field gets the
  catalog default (fill);
* a recognized ``type`` with an invariant violation gets corrected
  (embedded thickness clamp, canonical scale reorder for wall mounts);
* unknown/malformed/absent ``type`` leaves the object untouched;
* a PRESENT value is never overwritten (user edits and explicit LLM
  output win).

Pure and dependency-light by design: no I/O, no LLM, no Godot imports —
importable from the service, the tests, and (later) the builder alike.
Idempotent: filling only-absent fields and converging corrections make
re-application a no-op (spec D-3).

WB-027 Phase 1 (spec R-3): the CATALOG dict is now constructed from the
rule records (``data/rules/seed.yaml`` via ``engine.rules``) instead of
inline literals — the record's data, this module's types and pass. The
embedded-thickness backstop is sourced from the same records, ending the
build.py mirror drift (tests/test_catalog.py asserts equality).
"""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass

from engine.rules import get_rules

logger = logging.getLogger(__name__)

# Sourced from the rule records' global section (spec R-4) — the former
# hardcoded mirror of godot_builder.build's constant. Same value, one home.
EMBEDDED_THICKNESS_MAX = get_rules().global_.embedded_thickness_max


@dataclass(frozen=True)
class CatalogEntry:
    """One known object type (spec R-1).

    ``default_scale`` is ``(width, height, thickness)``; for wall-mounted
    types the builder's canonical convention maps these to schema axes by
    magnitude (width = max, height = mid, thickness = min — the amendment-5
    reorder). ``default_mount`` is ``(anchor, relation, height)`` or None;
    it only fills an ABSENT mount — the LLM's wall assignment always wins.
    """

    type: str
    default_scale: tuple[float, float, float]
    default_mount: tuple[str, str, float] | None
    collision: str
    clearance: float = 0.05
    apron: bool = False
    kind: str = "primitive"
    primitive: str = "CubeMesh"


# The tavern vocabulary (spec R-1), now built from the rule records
# (WB-027 spec R-3). Wall anchors in default_mount are neutral prefills
# ("wall_north") — the LLM's or user's wall choice wins because fills only
# apply to absent mounts.
def _entries_from_records() -> tuple[CatalogEntry, ...]:
    rules = get_rules()
    return tuple(
        CatalogEntry(
            type=rec.type,
            default_scale=(rec.size.w, rec.size.h, rec.size.d),
            default_mount=(
                (rec.mount.anchor, rec.mount.relation, rec.mount.height)
                if rec.mount is not None
                else None
            ),
            collision=rec.collision,
            clearance=rec.clearance,
            apron=rec.apron,
            kind=rec.kind,
            primitive=rec.primitive,
        )
        for rec in rules.records.values()
    )


CATALOG: dict[str, CatalogEntry] = {
    entry.type: entry for entry in _entries_from_records()
}

# Types already reported missing by the R-6 fallback warning (once per type
# per process — a 24-object scene must not warn 24 times).
_WARNED_TYPES: set[str] = set()


def _wall_relation(obj: dict, entry: CatalogEntry) -> str | None:
    """Effective wall relation for this object, or None.

    Uses the object's own mount when present, else the entry default (the
    same mount apply_catalog would fill) — corrections therefore also cover
    objects the LLM left unmounted.
    """
    mount = obj.get("mount")
    if mount is None:
        mount = (
            {"anchor": entry.default_mount[0], "relation": entry.default_mount[1]}
            if entry.default_mount is not None
            else None
        )
    if mount is None:
        return None
    anchor, relation = mount.get("anchor"), mount.get("relation")
    if isinstance(anchor, str) and anchor.startswith("wall"):
        return relation if isinstance(relation, str) else None
    return None


def _canonicalize_scale(obj: dict, entry: CatalogEntry, label: str,
                        notes: list[str]) -> None:
    """Wall-mount scale corrections (spec R-2): canonical reorder + clamp.

    Reorder: width = max, height = mid, thickness = min (amendment 5's
    proven fix for the 185751 window-sliver class). Clamp: embedded
    thickness above EMBEDDED_THICKNESS_MAX. Both guarded so a second
    application is a no-op.
    """
    scale = obj.get("scale")
    if not isinstance(scale, dict) or not {"x", "y", "z"} <= set(scale):
        return
    values = [scale.get(k) for k in ("x", "y", "z")]
    if not all(isinstance(v, (int, float)) for v in values):
        return
    relation = _wall_relation(obj, entry)
    if relation is None:
        return  # floor/ceiling mounts own their scale orientation
    ordered = sorted((float(v) for v in values), reverse=True)
    if values != ordered:  # not already width>=height>=thickness
        for key, v in zip(("x", "y", "z"), ordered):
            scale[key] = v
        notes.append(
            f"catalog: {label} scale reordered to canonical "
            f"width/height/thickness ({ordered[0]:.2f}/{ordered[1]:.2f}/"
            f"{ordered[2]:.2f})"
        )
    if relation == "embedded" and ordered[2] > EMBEDDED_THICKNESS_MAX:
        scale["z"] = EMBEDDED_THICKNESS_MAX
        notes.append(
            f"catalog: {label} embedded thickness clamped "
            f"{ordered[2]:.2f} -> {EMBEDDED_THICKNESS_MAX}"
        )


def _apply_to_object(obj: dict, notes: list[str]) -> None:
    """Catalog pass for one object dict (spec R-2). Mutates ``obj``."""
    if not isinstance(obj, dict):
        return
    t = obj.get("type")
    entry = CATALOG.get(t) if isinstance(t, str) else None
    if entry is None:
        if isinstance(t, str) and t and t not in _WARNED_TYPES:
            # WB-027 spec R-6: a typed object with no rule record is reported,
            # never silently absent (the object itself stays untouched).
            _WARNED_TYPES.add(t)
            logger.warning("rules: no record for type '%s'; built-in defaults apply", t)
        return  # unknown/malformed/absent type — untouched (fallback)
    label = f"{t} '{obj.get('id', '?')}'"
    if obj.get("mount") is None and entry.default_mount is not None:
        anchor, relation, height = entry.default_mount
        obj["mount"] = {
            "anchor": anchor,
            "relation": relation,
            "offset_along": 0.0,
            "height": height,
        }
        notes.append(
            f"catalog: {label} mount filled from default "
            f"({anchor}/{relation}, height {height})"
        )
    if "clearance" not in obj and entry.clearance != 0.05:
        obj["clearance"] = entry.clearance
        notes.append(
            f"catalog: {label} clearance filled to {entry.clearance}"
        )
    _canonicalize_scale(obj, entry, label, notes)


def apply_catalog(scene: dict) -> tuple[dict, list[str]]:
    """Apply the catalog to a scene JSON dict (spec R-2).

    Returns ``(scene, notes)``: a deep-copied scene with fills/corrections
    applied, plus human-readable notes for the UI. Never raises on content
    — malformed objects are simply left untouched; schema validation is the
    caller's job (service review/to-builder re-validate after this pass).
    """
    out = deepcopy(scene)
    notes: list[str] = []
    if not isinstance(out, dict):
        return out, notes
    for room in out.get("rooms") or []:
        if not isinstance(room, dict):
            continue
        for obj in room.get("objects") or []:
            _apply_to_object(obj, notes)
    return out, notes


def catalog_api() -> dict:
    """JSON-safe catalog dump for GET /api/catalog (spec R-4)."""
    return {
        t: {
            "default_scale": list(e.default_scale),
            "default_mount": (
                list(e.default_mount) if e.default_mount is not None else None
            ),
            "collision": e.collision,
            "clearance": e.clearance,
            "apron": e.apron,
            "kind": e.kind,
            "primitive": e.primitive,
        }
        for t, e in CATALOG.items()
    }


