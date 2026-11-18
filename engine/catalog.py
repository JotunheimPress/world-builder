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
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

# Mirrors godot_builder.build.EMBEDDED_THICKNESS_MAX (the amendment-4
# backstop). Duplicated rather than imported so this module stays free of
# Godot-builder dependencies; tests/test_catalog.py asserts equality.
EMBEDDED_THICKNESS_MAX = 0.5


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


# The tavern vocabulary (spec R-1). Wall anchors in default_mount are
# neutral prefills ("wall_north") — the LLM's or user's wall choice wins
# because fills only apply to absent mounts.
CATALOG: dict[str, CatalogEntry] = {
    entry.type: entry
    for entry in (
        CatalogEntry("door", (1.2, 2.4, 0.2), ("wall_north", "embedded", 0.0),
                     "box", apron=True),
        CatalogEntry("window", (1.8, 1.5, 0.15), ("wall_north", "embedded", 1.0),
                     "box"),
        CatalogEntry("sconce", (0.3, 0.6, 0.1), ("wall_north", "adjacent", 1.9),
                     "none"),
        CatalogEntry("torch", (0.2, 0.5, 0.2), ("wall_north", "adjacent", 1.9),
                     "none"),
        CatalogEntry("painting", (1.0, 0.8, 0.05), ("wall_north", "adjacent", 1.5),
                     "none"),
        CatalogEntry("mirror", (0.9, 1.2, 0.05), ("wall_north", "adjacent", 1.4),
                     "none"),
        CatalogEntry("chandelier", (1.0, 0.8, 1.0), ("ceiling", "hanging", 0.0),
                     "box"),
        CatalogEntry("fireplace", (2.4, 1.6, 0.8), ("floor", "on", 0.0),
                     "box", clearance=0.2),
        CatalogEntry("table", (1.8, 0.8, 1.0), ("floor", "on", 0.0),
                     "box", clearance=0.1),
        CatalogEntry("round_table", (1.8, 0.8, 1.8), ("floor", "on", 0.0),
                     "cylinder", clearance=0.1),
        CatalogEntry("chair", (0.5, 0.9, 0.5), ("floor", "on", 0.0), "box"),
        CatalogEntry("bench", (1.6, 0.5, 0.5), ("floor", "on", 0.0), "box"),
        CatalogEntry("shelf", (1.2, 2.0, 0.4), ("floor", "on", 0.0), "box"),
        CatalogEntry("rug", (2.5, 0.02, 1.8), ("floor", "on", 0.0), "none"),
        CatalogEntry("barrel", (0.6, 0.9, 0.6), ("floor", "on", 0.0), "cylinder"),
        CatalogEntry("crate", (0.6, 0.6, 0.6), ("floor", "on", 0.0), "box"),
        CatalogEntry("plant", (0.5, 1.0, 0.5), ("floor", "on", 0.0), "none"),
    )
}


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


