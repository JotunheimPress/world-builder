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
import math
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
    # Phase 1.1 enforced invariants (WB-027 spec R-8), from the rule records
    floor_reaching: bool = False
    mount_height_range: tuple[float, float] | None = None
    scale_ranges: dict[str, tuple[float, float]] | None = None
    wall_axis_order: str = "whd"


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
            floor_reaching=rec.floor_reaching,
            mount_height_range=rec.mount_height_range,
            wall_axis_order=rec.wall_axis_order,
            scale_ranges=(
                {k: tuple(v) for k, v in rec.scale_ranges.items()}
                if rec.scale_ranges
                else None
            ),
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
                        notes: list[str], relation: str | None) -> None:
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
    if relation is None:
        _clamp_scale_ranges(obj, entry, label, notes, relation)
        return  # floor/ceiling mounts own their scale orientation
    ordered = sorted((float(v) for v in values), reverse=True)
    # WB-027 Phase 1.1 (spec R-8): per-type canonical axis order — the
    # amendment-5 width=max convention fits windows but produced 1-m-tall
    # doors; the record's wall_axis_order (door: "hwd") maps the largest
    # emitted scale to the right axis. Must end with "d" (thickness min).
    axis_of = {"w": "x", "h": "y", "d": "z"}
    target = dict(zip((axis_of[ch] for ch in entry.wall_axis_order), ordered))
    if {k: scale[k] for k in ("x", "y", "z")} != target:
        scale.update(target)
        notes.append(
            f"catalog: {label} scale reordered to canonical "
            f"{entry.wall_axis_order} "
            f"({ordered[0]:.2f}/{ordered[1]:.2f}/{ordered[2]:.2f})"
        )
    if relation == "embedded" and ordered[2] > EMBEDDED_THICKNESS_MAX:
        scale["z"] = EMBEDDED_THICKNESS_MAX
        notes.append(
            f"catalog: {label} embedded thickness clamped "
            f"{ordered[2]:.2f} -> {EMBEDDED_THICKNESS_MAX}"
        )
    _clamp_scale_ranges(obj, entry, label, notes, relation)


def _clamp_scale_ranges(obj: dict, entry: CatalogEntry, label: str,
                        notes: list[str], relation: str | None) -> None:
    """WB-027 Phase 1.1 (spec R-8): clamp emitted scale into the record's
    per-axis ranges. Wall mounts clamp the canonical axes (w=x, h=y, d=z,
    post-reorder); floor/ceiling mounts clamp every axis to the union
    bounds (symmetric fixtures). Idempotent."""
    ranges = entry.scale_ranges
    if not ranges:
        return
    scale = obj.get("scale")
    if not isinstance(scale, dict):
        return
    if relation is not None:
        axes = [("x", ranges.get("w")), ("y", ranges.get("h")), ("z", ranges.get("d"))]
    else:
        lo = min(lo for lo, _ in ranges.values())
        hi = max(hi for _, hi in ranges.values())
        axes = [(k, (lo, hi)) for k in ("x", "y", "z")]
    for axis, rng in axes:
        if rng is None:
            continue
        lo, hi = rng
        v = scale.get(axis)
        if not isinstance(v, (int, float)) or lo <= v <= hi:
            continue
        clamped = min(max(float(v), lo), hi)
        scale[axis] = clamped
        notes.append(
            f"rules: {label} scale.{axis} clamped {v:.2f} -> {clamped:.2f}"
        )


def _enforce_mount_height(obj: dict, entry: CatalogEntry, label: str,
                          notes: list[str], relation: str | None) -> None:
    """WB-027 Phase 1.1 (spec R-8): wall-mount height invariants.

    ``floor_reaching`` types (door) sit ON the floor whatever the model
    emitted; other types clamp into the record's height range. The 2026-
    11-19 live run showed the removed prose was the only thing holding
    doors to the floor — this is its code replacement.
    """
    if relation is None:
        return
    mount = obj.get("mount")
    if not isinstance(mount, dict):
        return
    h = mount.get("height")
    if not isinstance(h, (int, float)):
        return
    if entry.floor_reaching:
        if h != 0.0:
            mount["height"] = 0.0
            notes.append(
                f"rules: {label} floor-reaching height forced to 0 (was {h})"
            )
        return
    if entry.mount_height_range is None:
        return
    lo, hi = entry.mount_height_range
    if lo <= h <= hi:
        return
    clamped = min(max(float(h), lo), hi)
    mount["height"] = clamped
    notes.append(f"rules: {label} mount height clamped {h} -> {clamped}")


def _clamp_offset_along(obj: dict, label: str, notes: list[str],
                        room_size: tuple[float, float, float] | None) -> None:
    """WB-027 Phase 1.1 extension: keep wall mounts fully INSIDE their wall.

    The 20:36 live run had a window at offset 4.0 on a 7.5 m wall — 1.25 m
    of window outside the boundary, because no pass clamped offset_along.
    Clamp: |offset| <= wall_len/2 - width/2 - 0.05 (post-reorder width).
    The plan editor can still drag to the wall ends; it just cannot push
    an object past them. Idempotent.
    """
    mount = obj.get("mount")
    if not isinstance(mount, dict) or room_size is None:
        return
    anchor = mount.get("anchor")
    if anchor not in ("wall_north", "wall_south", "wall_east", "wall_west"):
        return
    wall_len = room_size[0] if anchor in ("wall_north", "wall_south") else room_size[2]
    scale = obj.get("scale")
    width = scale.get("x") if isinstance(scale, dict) else None
    half = width / 2.0 if isinstance(width, (int, float)) else 0.3
    limit = max(0.05, wall_len / 2.0 - half - 0.05)
    off = mount.get("offset_along")
    if not isinstance(off, (int, float)) or abs(off) <= limit:
        return
    clamped = round(math.copysign(limit, off), 3)
    mount["offset_along"] = clamped
    notes.append(
        f"catalog: {label} offset_along clamped {off:.2f} -> {clamped:.2f} "
        f"(wall {wall_len:.1f} m)"
    )


def _apply_to_object(obj: dict, notes: list[str],
                     room_size: tuple[float, float, float] | None = None) -> None:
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
    # WB-027 Phase 1.1 (spec R-8): enforced per-type invariants — mount
    # height first (it doesn't depend on scale), then scale ranges.
    relation = _wall_relation(obj, entry)
    _enforce_mount_height(obj, entry, label, notes, relation)
    _canonicalize_scale(obj, entry, label, notes, relation)
    # after _canonicalize_scale: scale.x is the canonical width
    _clamp_offset_along(obj, label, notes, room_size)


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
        size = room.get("size") or {}
        room_size = None
        if isinstance(size, dict) and {"x", "y", "z"} <= set(size):
            room_size = (size["x"], size["y"], size["z"])
        for obj in room.get("objects") or []:
            _apply_to_object(obj, notes, room_size)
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


