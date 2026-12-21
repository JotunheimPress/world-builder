"""WB-027 Phase 2, stage 3 — the solver (spec R-5).

Turns an intent (inventory + rough placement, no coordinates) into a full
scene draft: wall slots, floor grid, `count_per` spawning with code-owned
associations, clear-zone avoidance, deterministic naming. The placement
passes remain the enforcement layer (D-6): everything the solver proposes
is re-checked by `apply_catalog` + `_placement_passes` downstream.

Slice 1 scope (spec): wall slots with tangent spacing, centred doors,
flank pairs, floor grid with table spacing, chair rings via `count_per`,
door-apron and fireplace clear zones, fixture lights, over-count warnings.
"""

from __future__ import annotations

import math
import logging
import re
from dataclasses import dataclass, field

from models.intent import IntentOutput, IntentItem
from engine.catalog import CATALOG
from engine.rules import get_rules

log = logging.getLogger(__name__)

# schema G-3: at most 24 objects / 24 lights per room
MAX_OBJECTS = 24
MAX_LIGHTS = 24

DEFAULT_ROOM = (12.0, 4.0, 9.0)
WALL_MARGIN = 0.6          # keep fixture edges this far off wall corners
TANGENT_GAP = 0.5          # min edge gap between wall fixtures (prompt rule)
FLOOR_MARGIN = 1.0         # furniture keeps this far off the walls
TABLE_MIN_SEPARATION = 1.2 # min edge gap between tables (chair clearance)
CHAIR_GAP = 0.35           # chair edge to table edge
APRON_DEPTH = 1.0          # door apron (build.DOOR_APRON's rule value)
FIRE_CLEAR = 1.2           # fireplace clear zone (record relation)
# The enforcement passes push furniture CENTERs ~2 m off doors/hearths
# (apron + door half + object half). The solver excludes centres from a
# matching rect so its draft never needs post-hoc pushes that break rings.
SOLVER_APRON = APRON_DEPTH + 1.2
SOLVER_FIRE_CLEAR = FIRE_CLEAR + 1.0

_WALL_NORMAL = {  # unit vector pointing INTO the room from the wall
    "wall_north": (0.0, 1.0), "wall_south": (0.0, -1.0),
    "wall_east": (-1.0, 0.0), "wall_west": (1.0, 0.0),
}


class _RoomFull(Exception):
    """Internal: the 24-object schema cap was reached (spec G-3)."""


class SolverError(RuntimeError):
    """The intent could not be solved at all (e.g. no usable items)."""


@dataclass
class SolverResult:
    scene_dict: dict
    warnings: list[str] = field(default_factory=list)
    # WB-031 R-6.2: objects the resolver could not place - omitted from the
    # scene and surfaced to the user (needs-placement tray).
    needs_placement: list[dict] = field(default_factory=list)


def _resolve_type(type_name: str, records: dict) -> str | None:
    """Exact type, else alias -> canonical type, else None."""
    if type_name in records:
        return type_name
    for t, rec in records.items():
        if type_name in rec.aliases:
            return t
    return None


def _count_per_for(records: dict, t: str) -> dict | None:
    """The type's count_per relation info, or None."""
    rec = records.get(t)
    if rec is None:
        return None
    for rel in rec.relations:
        if "count_per" in rel:
            return rel["count_per"]
    return None


def _wall_axis(place: str, size) -> tuple[float, float, float, float]:
    """(fixed_coord, tangent_axis, wall_len, yaw) for a wall place."""
    sx, _, sz = size
    if place == "wall_north":
        return -sz / 2.0, "x", sx, 0.0
    if place == "wall_south":
        return sz / 2.0, "x", sx, 0.0
    if place == "wall_east":
        return sx / 2.0, "z", sz, -90.0
    return -sx / 2.0, "z", sz, 90.0


def _in_clear_zones(x: float, z: float, zones: list[tuple]) -> bool:
    """True if (x, z) falls inside any exclusion rect (x0, x1, z0, z1)."""
    return any(lo_x <= x <= hi_x and lo_z <= z <= hi_z
               for (lo_x, hi_x, lo_z, hi_z) in zones)


def _free_spans(occ: list[tuple[float, float]],
                usable_half: float) -> list[tuple[float, float]]:
    """Free intervals along one wall between occupied (lo, hi) spans."""
    spans: list[tuple[float, float]] = []
    cur = -usable_half
    for lo, hi in sorted(occ):
        if lo > cur:
            spans.append((cur, lo))
        cur = max(cur, hi)
    if cur < usable_half:
        spans.append((cur, usable_half))
    return spans


def _wall_spans(objects: list[dict]) -> dict[str, list[tuple[float, float, str]]]:
    """WB-037 R-3: RAW along-wall spans (off +/- width/2) derived from the
    PLACED objects (not the solver's bookkeeping), so a placement path that
    put an object on a wall without registering is still caught.
    {wall: [(lo, hi, id)]}. Callers apply the TANGENT_GAP separation and
    apron inflation themselves - inflating here too would double-count."""
    spans: dict[str, list[tuple[float, float, str]]] = {}
    for obj in objects:
        mount = obj.get("mount") or {}
        anchor = mount.get("anchor")
        if not isinstance(anchor, str) or not anchor.startswith("wall"):
            continue
        entry = CATALOG.get(obj["type"])
        width = entry.default_scale[0] if entry else 0.5
        off = mount.get("offset_along") or 0.0
        half = width / 2
        spans.setdefault(anchor, []).append((off - half, off + half, obj["id"]))
    return spans


def _safe_id(text: str, fallback: str) -> str:
    """Sanitize to the schema id rule ^[a-z0-9_]+$ (1-64).

    ``isidentifier()`` is NOT enough — it accepts uppercase and Unicode
    letters, and the 20:36 live fallback fired on archetype "Tavern"
    leaking into rooms.0.id.
    """
    t = re.sub(r"[^a-z0-9_]+", "_", (text or "").lower())
    t = re.sub(r"_+", "_", t).strip("_")
    if not t:
        return fallback
    if not t[0].isalpha() or not all(c in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in t):
        t = "room_" + t
    return t[:64] or fallback


def _wall_violation_ids(objects: list[dict]) -> dict[str, list[str]]:
    """WB-037 R-3.1: per wall, ids violating the distribution invariant -
    a span overlapping a neighbor's, or intruding into a door apron zone.
    Doors are anchors and never victims. Pure; O(n log n) per wall."""
    spans = _wall_spans(objects)
    aprons: dict[str, list[tuple[float, float]]] = {}
    for obj in objects:
        if obj["type"] != "door":
            continue
        m = obj.get("mount") or {}
        pl = m.get("anchor")
        if not isinstance(pl, str) or not pl.startswith("wall"):
            continue
        w = CATALOG["door"].default_scale[0]
        off = m.get("offset_along") or 0.0
        aprons.setdefault(pl, []).append((off - w / 2 - 0.3, off + w / 2 + 0.3))
    bad: dict[str, set[str]] = {}
    for pl in sorted(spans):
        lst = sorted(spans[pl])
        door_ids = {o["id"] for o in objects
                    if o["type"] == "door"
                    and (o.get("mount") or {}).get("anchor") == pl}
        for i in range(len(lst) - 1):
            # raw edge gap must be >= TANGENT_GAP (1e-6 float tolerance:
            # exactly-tangent placements land 1e-16 apart)
            if lst[i][1] + TANGENT_GAP > lst[i + 1][0] + 1e-6:
                a, b = lst[i][2], lst[i + 1][2]
                victim = b if a in door_ids else (
                    a if b in door_ids else max(a, b))
                bad.setdefault(pl, set()).add(victim)
        for lo, hi, oid in lst:
            if oid in door_ids:
                continue
            for alo, ahi in aprons.get(pl, []):
                if lo < ahi - 1e-6 and hi > alo + 1e-6:
                    bad.setdefault(pl, set()).add(oid)
    return {pl: sorted(ids) for pl, ids in bad.items()}


def _fixup_wall_distribution(objects: list[dict], lights: list[dict],
                             size: tuple[float, float, float]) -> list[str]:
    """WB-037 R-3.2: re-allocate violators into the largest free span that
    fits (id order, greedy - deterministic). Returns ids that could not be
    re-allocated anywhere on their wall."""
    unfixable: list[str] = []
    by_id = {o["id"]: o for o in objects}
    for pl in sorted(_wall_violation_ids(objects)):
        fixed, tangent, wall_len, _ = _wall_axis(pl, size)
        usable_half = (wall_len - 2 * WALL_MARGIN) / 2
        for vid in sorted(_wall_violation_ids(objects).get(pl, [])):
            obj = by_id[vid]
            width = CATALOG[obj["type"]].default_scale[0]
            occ2: list[tuple[float, float]] = []
            for o in objects:
                if o["id"] == vid:
                    continue
                m = o.get("mount") or {}
                if m.get("anchor") != pl:
                    continue
                w2 = CATALOG[o["type"]].default_scale[0]
                o2 = m.get("offset_along") or 0.0
                occ2.append((o2 - w2 / 2 - TANGENT_GAP / 2,
                             o2 + w2 / 2 + TANGENT_GAP / 2))
            fitting = [sp for sp in _free_spans(occ2, usable_half)
                       if sp[1] - sp[0] >= width + TANGENT_GAP]
            if not fitting:
                unfixable.append(vid)
                continue
            lo, hi = max(fitting, key=lambda sp: sp[1] - sp[0])
            new_off = round((lo + hi) / 2, 3)
            obj["mount"]["offset_along"] = new_off
            if tangent == "x":
                obj["position"]["x"] = new_off
            else:
                obj["position"]["z"] = new_off
            nx_, nz_ = _WALL_NORMAL[pl]
            for lt in lights:
                if lt.get("parent_id") == vid:
                    lt["position"] = (
                        {"x": new_off + nx_ * 0.3,
                         "y": lt["position"]["y"], "z": fixed + nz_ * 0.3}
                        if tangent == "x" else
                        {"x": fixed + nx_ * 0.3, "y": lt["position"]["y"],
                         "z": new_off + nz_ * 0.3})
    return unfixable


def _enforce_distribution(objects: list[dict], lights: list[dict],
                          size: tuple[float, float, float],
                          warnings: list[str]) -> None:
    """WB-037 R-3: check the wall distribution invariant on the final
    placement, fix-up violators, and raise SolverError when stacking cannot
    be resolved (R-3.3) - a stacked scene never reaches the pane."""
    bad = _wall_violation_ids(objects)
    if not bad:
        return
    moved = sorted({vid for ids in bad.values() for vid in ids})
    unfixable = _fixup_wall_distribution(objects, lights, size)
    still = _wall_violation_ids(objects)
    if still or unfixable:
        parts = [f"{pl}: {ids}" for pl, ids in sorted(still.items())]
        if unfixable:
            parts.append(f"no free span for {sorted(set(unfixable))}")
        raise SolverError(
            "WB-037 wall distribution invariant unsatisfiable after "
            "fix-up: " + "; ".join(parts))
    warnings.append(
        "WB-037 invariant fix-up re-allocated "
        f"{len(moved)} wall object(s): {moved}")


CHAIR_ASSOC_RADIUS = 1.8  # m: chair center to table center (test-pinned)


def associate_furniture_sets(objects: list[dict], records: dict,
                             radius: float = CHAIR_ASSOC_RADIUS) -> int:
    """WB-036 follow-up: independently placed chairs associate with the
    nearest table within ring distance. The count_per chair-ring path sets
    the association itself; this pass catches chairs that arrived as plain
    floor items (the owner expects table+chairs to move as one assembly in
    the drawio pane). Deterministic; returns the number newly associated.
    Objects already associated (or parented) are never touched."""
    candidates = []
    for o in objects:
        if o.get("association") or o.get("parent_id"):
            continue
        rec = records.get(o.get("type"))
        if rec is None:
            continue
        # a chair-like candidate: its count_per relation targets a table type
        targets = {rel["count_per"]["target"] for rel in (rec.relations or [])
                   if "count_per" in rel and "target" in rel["count_per"]}
        if targets & {"table", "round_table"}:
            candidates.append(o)
    count = 0
    for chair in candidates:
        px = chair["position"]["x"]
        pz = chair["position"]["z"]
        best = None
        for o in objects:
            if o.get("type") not in ("table", "round_table"):
                continue
            dx = o["position"]["x"] - px
            dz = o["position"]["z"] - pz
            d = (dx * dx + dz * dz) ** 0.5
            if d <= radius and (best is None or d < best[0]):
                best = (d, o)
        if best is not None:
            chair["parent_id"] = best[1]["id"]
            chair["association"] = "furniture_set"
            count += 1
    return count


def solve_intent(intent: IntentOutput, *, user_prompt: str = "") -> SolverResult:
    """Stage-3 proposal: intent -> scene dict (spec R-5). Unsatisfiable
    requests become warnings/deferrals; the one hard failure is the WB-037
    wall distribution invariant (SolverError when stacked fixtures cannot
    be resolved by fix-up - a stacked scene never reaches the pane)."""
    rules = get_rules()
    records = rules.records
    warnings: list[str] = []
    # WB-031 R-6.2: objects the resolver could not place - omitted from the
    # scene and surfaced to the user (needs-placement tray).
    needs_placement: list[dict] = []

    def _defer(type_name: str, count: int, place: str, reason: str) -> None:
        if count > 0:
            needs_placement.append(
                {"type": type_name, "count": count,
                 "place": place, "reason": reason})

    # --- room ------------------------------------------------------------
    # D-4: the model echoes explicit dimensions; a tiny room for a big
    # inventory is rejected and expanded (the 2026-11-19 20:12 live run
    # emitted 3 x 2 x 3 m for a full tavern — nothing could fit).
    if intent.room is not None:
        sx = max(3.0, min(50.0, intent.room.x))
        sy = max(2.0, min(50.0, intent.room.y))
        sz = max(3.0, min(50.0, intent.room.z))
        floor_need = 0.0
        wall_need = 0.0
        for it in intent.items:
            t = _resolve_type(it.type, records)
            entry = CATALOG.get(t) if t else None
            if entry is None:
                continue
            w, _, d = entry.default_scale
            if entry.default_mount is None or entry.default_mount[0] in ("floor", "ceiling"):
                floor_need += it.count * (max(w, d) + 1.4) ** 2
            else:
                wall_need += it.count * (w + TANGENT_GAP)
        min_side = max(5.0, math.sqrt(floor_need) * 1.2, wall_need / 2)
        if sx < min_side or sz < min_side or sy < 2.6 or (sx * sz) < floor_need * 1.3:
            warnings.append(
                f"model room {sx:.1f} x {sz:.1f} m too small for the requested "
                f"inventory (~{floor_need:.0f} m2 of furniture); expanded to "
                f"{max(sx, min_side):.1f} x {max(sz, min_side):.1f} m"
            )
            sx = max(sx, min_side)
            sz = max(sz, min_side)
            sy = max(sy, 2.6)
    else:
        sx, sy, sz = DEFAULT_ROOM
    size = (sx, sy, sz)

    objects: list[dict] = []
    lights: list[dict] = []
    zones: list[tuple[float, float, float, float]] = []  # exclusion rects (x0,x1,z0,z1)
    counters: dict[str, int] = {}
    # WB-037 R-3.1: the 24-object cap legitimately shortens counts, so the
    # conservation check is skipped when it fires (warning already emitted).
    room_full = False

    def _new(otype: str) -> tuple[dict, str]:
        if len(objects) >= MAX_OBJECTS:
            raise _RoomFull()
        n = counters.get(otype, 0) + 1
        counters[otype] = n
        oid = f"{otype}_{n:02d}"
        entry = CATALOG.get(otype)
        w, h, d = entry.default_scale if entry else (0.5, 0.5, 0.5)
        obj = {
            "id": oid, "name": f"{otype.replace('_', ' ').title()} {n}",
            "type": otype, "kind": "primitive",
            "primitive": "CylinderMesh" if (entry and entry.collision == "cylinder") else "CubeMesh",
            "position": {"x": 0.0, "y": 0.0, "z": 0.0},
            "rotation_deg": {"x": 0, "y": 0, "z": 0},
            "scale": {"x": w, "y": h, "z": d},
            "collision": entry.collision if entry else "box",
        }
        return obj, oid

    def _add_light(parent_id: str, pos, energy: float, color: str, kind="omni"):
        lights.append({
            "id": f"light_{parent_id}", "kind": kind,
            "position": {"x": round(pos[0], 3), "y": round(pos[1], 3), "z": round(pos[2], 3)},
            "energy": energy, "color": color, "parent_id": parent_id,
        })

    try:
        # --- resolve items ------------------------------------------------------
        wall_items: dict[str, list[IntentItem]] = {}
        ceiling_items: list[IntentItem] = []
        floor_items: list[IntentItem] = []
        for it in intent.items:
            t = _resolve_type(it.type, records)
            if t is None or t not in CATALOG:
                warnings.append(f"no rule record for requested type '{it.type}'; skipped")
                continue
            it.type = t
            place = it.place
            rec_mount = records[t].mount
            anchor = rec_mount.anchor if rec_mount else "floor"
            if place is None:
                place = anchor if anchor in _WALL_NORMAL or anchor in ("floor", "ceiling") else "floor"
            if place.startswith("wall"):
                if rec_mount is not None and rec_mount.anchor == "floor":
                    floor_items.append(it)  # wall-backed floor piece (fireplace)
                else:
                    wall_items.setdefault(place, []).append(it)
            elif place == "ceiling":
                ceiling_items.append(it)
            else:
                floor_items.append(it)

        # --- wall slots: fireplaces first (wall-backed anchors), then fixtures --
        # WB-034: per-wall occupied along-spans. Fireplaces register first
        # (they are the big wall-backed anchors), so sconces/windows allocate
        # into the FREE spans instead of stacking on a door or hearth.
        wall_occupied: dict[str, list[tuple[float, float]]] = {}

        def _allocate_center(place: str, usable_half: float,
                             need: float = 0.0) -> float | None:
            """Center of the largest free span that fits `need` metres along
            the wall (greedy); None when nothing fits (WB-037 R-2.2: callers
            defer instead of stacking or crashing on an exhausted wall)."""
            fitting = [sp for sp in _free_spans(wall_occupied.get(place, []),
                                                usable_half)
                       if sp[1] - sp[0] >= need]
            if not fitting:
                return None
            lo, hi = max(fitting, key=lambda sp: sp[1] - sp[0])
            return (lo + hi) / 2

        # --- fireplaces (floor-mounted, wall-backed) + their clear zones --------
        fire_centers: list[tuple[float, float, str]] = []
        for it in list(floor_items):
            if it.type != "fireplace":
                continue
            floor_items.remove(it)
            place = it.place if it.place and it.place.startswith("wall") else "wall_north"
            # WB-031 R-6.1 (opposite-wall rule): fireplaces never share a wall
            # with a door - the prompt's "main door opposite the fireplace" is
            # a hard constraint, so the hearth moves to the opposite wall.
            door_walls = {pl for pl, its in wall_items.items()
                          if any(i.type == "door" for i in its)}
            if place in door_walls:
                opp = {"wall_north": "wall_south", "wall_south": "wall_north",
                       "wall_east": "wall_west", "wall_west": "wall_east"}[place]
                if opp not in door_walls:
                    warnings.append(
                        f"fireplace moved from {place} to {opp} "
                        "(opposite-wall rule: a door is on this wall)")
                    place = opp
                else:
                    warnings.append(
                        f"opposite-wall rule: both {place} and {opp} hold doors "
                        "- keeping the fireplace there")
            fixed, tangent, wall_len, yaw = _wall_axis(place, size)
            entry = CATALOG["fireplace"]
            depth = entry.default_scale[2]
            nx, nz = _WALL_NORMAL[place]
            n = min(it.count, max(1, int(wall_len // (entry.default_scale[0] + 1.0))))
            if n < it.count:
                warnings.append(f"{it.count} fireplaces don't fit on {place}: placed {n}")
                _defer("fireplace", it.count - n, place,
                       f"no wall space on {place} beside existing fixtures")
            usable = wall_len - 2 * WALL_MARGIN
            # WB-034: allocate centers in the largest free spans (doors on the
            # same wall push the hearth along it at SOLVE time, so the
            # resolution-time apron slide becomes a no-op).
            offs = []
            for _i in range(n):
                # WB-037: width-aware allocation; the registration span uses
                # +/- 0.25 margins, so a fitting span needs width + 0.5.
                off = _allocate_center(place, usable / 2,
                                       entry.default_scale[0] + 0.5)
                if off is None:
                    warnings.append(
                        f"fireplace: no free span left on {place} for "
                        f"{n - _i} more unit(s)")
                    _defer("fireplace", n - _i, place,
                           f"no wall space on {place} beside existing fixtures")
                    break
                offs.append(off)
                wall_occupied.setdefault(place, []).append(
                    (off - entry.default_scale[0] / 2 - 0.25,
                     off + entry.default_scale[0] / 2 + 0.25))
            for off in offs:
                obj, oid = _new("fireplace")
                obj["rotation_deg"]["y"] = yaw
                if tangent == "x":
                    # WB-034 (corrected): _WALL_NORMAL points INTO the room and
                    # `fixed` is the SIGNED face coordinate - so the center is
                    # face + inward_normal * (half-depth + gap). The earlier
                    # `-fixed` mirrored the face to the opposite side of the
                    # room and the resolution clamp masked it.
                    obj["position"] = {"x": off, "y": 0.0, "z": fixed + nz * (depth / 2 + 0.05)}
                else:
                    obj["position"] = {"x": fixed + nx * (depth / 2 + 0.05), "y": 0.0, "z": off}
                cx, cz = obj["position"]["x"], obj["position"]["z"]
                objects.append(obj)
                fire_centers.append((cx, cz, place))
                # WB-034: the hearth reserves its wall span so wall fixtures
                # (sconces/windows) allocate around it, not on top of it.
                half_w = entry.default_scale[0] / 2
                wall_occupied.setdefault(place, []).append(
                    (cx - half_w - 0.25, cx + half_w + 0.25) if tangent == "x"
                    else (cz - half_w - 0.25, cz + half_w + 0.25))
                w, _, _ = entry.default_scale
                # The zone must keep furniture CENTERS away: inflate the
                # footprint AABB by the largest floor-furniture half-extent
                # (round_table ~0.9) plus a gap, or a table center at the zone
                # edge still lands its footprint on the hearth (WB-034).
                inf = w / 2 + 1.0
                if tangent == "x":
                    zones.append((off - inf, off + inf,
                                  cz - SOLVER_FIRE_CLEAR - inf, cz + SOLVER_FIRE_CLEAR + inf))
                else:
                    zones.append((cx - SOLVER_FIRE_CLEAR - inf, cx + SOLVER_FIRE_CLEAR + inf,
                                  off - inf, off + inf))
                _add_light(oid, (cx + nx * 0.5, 1.0, cz + nz * 0.5), 2.5, "#ff9944")


        # --- wall fixtures ------------------------------------------------------
        door_pos: list[tuple[float, float, str]] = []  # (centre, width, wall) per door

        def _door_apron_rect(off: float, width: float, place: str):
            if place == "wall_north":
                return (off - width / 2 - 0.3, off + width / 2 + 0.3,
                        -sz / 2, -sz / 2 + SOLVER_APRON)
            if place == "wall_south":
                return (off - width / 2 - 0.3, off + width / 2 + 0.3,
                        sz / 2 - SOLVER_APRON, sz / 2)
            if place == "wall_west":
                return (-sx / 2, -sx / 2 + SOLVER_APRON,
                        off - width / 2 - 0.3, off + width / 2 + 0.3)
            return (sx / 2 - SOLVER_APRON, sx / 2,
                    off - width / 2 - 0.3, off + width / 2 + 0.3)

        for place, items in wall_items.items():
            fixed, tangent, wall_len, yaw = _wall_axis(place, size)
            usable_half = (wall_len - 2 * WALL_MARGIN) / 2
            occ = wall_occupied.setdefault(place, [])
            items.sort(key=lambda it: 0 if it.type == "door" else 1)
            for it in items:
                entry = CATALOG[it.type]
                width = entry.default_scale[0]
                fit = max(1, int((wall_len - 2 * WALL_MARGIN) // (width + TANGENT_GAP)))
                n = min(it.count, fit)
                if n < it.count:
                    warnings.append(
                        f"{it.count} {it.type} don't fit on {place} "
                        f"(room {wall_len:.0f} m): placed {n}"
                    )
                    _defer(it.type, it.count - n, place,
                           f"no wall space on {place} beside existing fixtures")
                if n == 0:
                    _defer(it.type, it.count, place,
                           "wall is fully occupied")
                    continue
                flank_off: float | None = None
                offs: list[float] | None = None
                if it.type == "door":
                    offs = [((i - (n - 1) / 2.0) * (width + 1.0)) for i in range(n)]
                elif (it.type in {p.a for p in intent.pairs if p.kind == "flank"}
                      and any(d[2] == place for d in door_pos)):
                    # WB-034: honor the intent's flank pair, but only if the
                    # span is free (the hearth may already reserve this wall);
                    # try both sides before falling back to allocation.
                    # 1e-6 tolerance: abutting spans are exactly tangent in
                    # the intent but land 1e-16 apart in floats.
                    dz = next(d for d in door_pos if d[2] == place)
                    for side in (1.0, -1.0):
                        flank = dz[0] + side * (dz[1] / 2 + width / 2 + TANGENT_GAP)
                        lo = flank - width / 2 - TANGENT_GAP / 2
                        hi = flank + width / 2 + TANGENT_GAP / 2
                        if all(hi <= olo + 1e-6 or lo >= ohi - 1e-6
                               for olo, ohi in occ):
                            # WB-037 R-1.2/R-2.1: the pair fixes exactly ONE
                            # unit and its span registers unconditionally;
                            # surplus units spread below (R-2.2) - none vanish.
                            flank_off = flank
                            occ.append((lo, hi))
                            break
                if offs is None:
                    offs = [] if flank_off is None else [flank_off]
                    spread = n - len(offs)
                    for _i in range(spread):
                        # WB-034 wall-slot allocation: largest free span center
                        # per item (greedy), instead of blind centering that
                        # stacked fixtures onto doors/hearths (the 175926 run).
                        # WB-037 R-2.2: width-aware - units that cannot fit
                        # defer with a warning instead of stacking/crashing.
                        off = _allocate_center(place, usable_half,
                                               width + TANGENT_GAP)
                        if off is None:
                            warnings.append(
                                f"{it.type}: no free span left on {place} for "
                                f"{spread - _i} more unit(s)")
                            _defer(it.type, spread - _i, place,
                                   f"no wall space on {place} beside existing fixtures")
                            break
                        offs.append(off)
                        occ.append((off - width / 2 - TANGENT_GAP / 2,
                                    off + width / 2 + TANGENT_GAP / 2))
                for off in offs:
                    if it.type == "door":
                        occ.append((off - width / 2 - TANGENT_GAP / 2,
                                    off + width / 2 + TANGENT_GAP / 2))
                for off in offs:
                    obj, oid = _new(it.type)
                    obj["rotation_deg"]["y"] = yaw
                    pos = ({"x": off, "y": 0.0, "z": fixed} if tangent == "x"
                           else {"x": fixed, "y": 0.0, "z": off})
                    obj["position"] = pos
                    rec = records[it.type]
                    if rec.mount is not None:
                        obj["mount"] = {
                            "anchor": place, "relation": rec.mount.relation,
                            "offset_along": round(off, 3),
                            "height": rec.mount.height,
                        }
                    objects.append(obj)
                    if it.type == "door":
                        zones.append(_door_apron_rect(off, width, place))
                        door_pos.append((off, width, place))
                    if it.type in ("sconce", "torch"):
                        nx, nz = _WALL_NORMAL[place]
                        mh = rec.mount.height if rec.mount else 1.9
                        _add_light(oid, (pos["x"] + nx * 0.3, mh + 0.1, pos["z"] + nz * 0.3),
                                   1.5, "#ffcc88", "spot")
        # --- ceiling fixtures ----------------------------------------------------
        for it in ceiling_items:
            obj, oid = _new(it.type)
            obj["position"] = {"x": 0.0, "y": sy, "z": 0.0}
            obj["mount"] = {"anchor": "ceiling", "relation": "hanging",
                            "offset_along": 0.0, "height": 0.0}
            objects.append(obj)
            _add_light(oid, (0.0, sy - 0.5, 0.0), 3.0, "#ffddaa")

        # --- floor furniture: tables first, then everything else on a grid ------
        table_types = [t for t in ("table", "round_table")]
        grid_pts: list[tuple[float, float]] = []
        table_pts: list[tuple[str, tuple[float, float], float]] = []

        def _free_floor_point(want_clear: float) -> tuple[float, float] | None:
            """Coarse grid over the free floor, spiral-out from the centre;
            skip clear zones and points closer than `want_clear` to taken ones."""
            x0, x1 = -sx / 2 + FLOOR_MARGIN, sx / 2 - FLOOR_MARGIN
            z0, z1 = -sz / 2 + FLOOR_MARGIN, sz / 2 - FLOOR_MARGIN
            step = 0.5
            cands = sorted(
                ((x0 + i * step, z0 + j * step)
                 for i in range(int((x1 - x0) / step) + 1)
                 for j in range(int((z1 - z0) / step) + 1)),
                key=lambda p: p[0] ** 2 + p[1] ** 2,
            )
            for (x, z) in cands:
                if _in_clear_zones(x, z, zones):
                    continue
                if any(math.hypot(x - px, z - pz) < want_clear for (px, pz) in grid_pts):
                    continue
                return (x, z)
            return None

        # A-2 evidence (WB-030): log what the intent actually asked for, so a
        # missing-object defect can be attributed to model emission vs solver.
        log.info("intent items: %s", ", ".join(
            f"{it.type}x{it.count}" for it in floor_items) or "(none)")
        seat_items: list[IntentItem] = []
        for it in floor_items:
            entry = CATALOG[it.type]
            cp = _count_per_for(records, it.type)
            if cp is not None and table_types:
                seat_items.append(it)  # seats ring around tables (below)
                continue
            if it.type in table_types:
                half_w = entry.default_scale[0] / 2
                want = half_w * 2 + TABLE_MIN_SEPARATION
                placed = 0
                for _ in range(it.count):
                    pt = _free_floor_point(want)
                    if pt is None:
                        warnings.append(
                            f"only {placed} of {it.count} {it.type} fit with "
                            f"{TABLE_MIN_SEPARATION} m spacing in {sx:.0f} x {sz:.0f} m"
                        )
                        _defer(it.type, it.count - placed, "floor",
                               f"no floor space with {TABLE_MIN_SEPARATION} m spacing")
                        break
                    grid_pts.append(pt)
                    obj, oid = _new(it.type)
                    obj["position"] = {"x": pt[0], "y": 0.0, "z": pt[1]}
                    obj["mount"] = {"anchor": "floor", "relation": "on",
                                    "offset_along": 0.0, "height": 0.0}
                    objects.append(obj)
                    table_pts.append((oid, pt, entry.default_scale[0], it.type))
                    placed += 1
            else:
                want = max(entry.default_scale[0], entry.default_scale[2]) + 0.6
                placed = 0
                for _ in range(it.count):
                    pt = _free_floor_point(want)
                    if pt is None:
                        warnings.append(f"only {placed} of {it.count} {it.type} fit on the floor")
                        _defer(it.type, it.count - placed, "floor",
                               "no free floor space")
                        break
                    grid_pts.append(pt)
                    obj, oid = _new(it.type)
                    obj["position"] = {"x": pt[0], "y": 0.0, "z": pt[1]}
                    rec = records[it.type]
                    if rec.mount is not None and rec.mount.anchor == "floor":
                        obj["mount"] = {"anchor": "floor", "relation": "on",
                                        "offset_along": 0.0, "height": 0.0}
                    objects.append(obj)
                    placed += 1

        # --- count_per: seat rings around their tables (D-3: code-owned) --------
        # WB-034 B2: the intent model intermittently omits seating (A-2: 2 of
        # 5 tavern runs had tables with no chairs). When tables were placed
        # and the intent emitted no seat item, default to chair rings - the
        # chair's count_per relation decides how many per table.
        if table_pts and not seat_items:
            if records.get("chair") is not None and _count_per_for(records, "chair") is not None:
                seat_items.append(IntentItem(type="chair", count=1))
                warnings.append(
                    "no seating requested for the table(s) — defaulting to "
                    "chair rings (count_per)"
                )
        for it in seat_items:
            cp = _count_per_for(records, it.type) or {}
            per_map = cp.get("by_diameter") or {}
            entry = CATALOG[it.type]
            half = max(entry.default_scale[0], entry.default_scale[2]) / 2
            if not table_pts:
                # no tables requested: seats fall back to floor-grid placement
                want = max(entry.default_scale[0], entry.default_scale[2]) + 0.6
                placed = 0
                for _ in range(it.count):
                    pt = _free_floor_point(want)
                    if pt is None:
                        break
                    grid_pts.append(pt)
                    obj, oid = _new(it.type)
                    obj["position"] = {"x": pt[0], "y": 0.0, "z": pt[1]}
                    obj["mount"] = {"anchor": "floor", "relation": "on",
                                    "offset_along": 0.0, "height": 0.0}
                    objects.append(obj)
                    placed += 1
                if placed < it.count:
                    warnings.append(f"only {placed} of {it.count} {it.type} fit on the floor")
                continue
            placed_total = 0
            target = cp.get("target")
            # YAML keys may arrive as floats ({1.2: 3}) — normalize once
            pmap = {float(k): int(v) for k, v in per_map.items()}
            usable = [(tid, tpt, tw) for (tid, tpt, tw, ttype) in table_pts
                      if target is None or ttype == target]
            if not usable and target is not None and table_pts:
                # LLM target/type mismatch (e.g. count_per.target=round_table
                # but the scene's tables are type "table") — seat around ANY
                # table rather than dropping the seating item entirely.
                warnings.append(
                    f"no {target} in the scene — seating around the tables")
                usable = [(tid, tpt, tw) for (tid, tpt, tw, _t) in table_pts]
            if not usable:
                warnings.append(
                    f"{it.type} requested but no table in the scene")
                continue
            # round-robin: every table gets its share before any gets a second
            caps = []
            for (tid, tpt, tw) in usable:
                per = 4
                if pmap:
                    dkeys = sorted(pmap)
                    chosen = dkeys[-1]
                    for k in dkeys:
                        if tw <= k + 0.01:
                            chosen = k
                            break
                    per = pmap[chosen]
                caps.append((tid, tpt, tw, per))
            ring_i = [0] * len(caps)
            while placed_total < it.count:
                progressed = False
                for gi, (tid, tpt, tw, per) in enumerate(caps):
                    if placed_total >= it.count or ring_i[gi] >= per:
                        continue
                    i = ring_i[gi]
                    ang = 2 * math.pi * i / max(per, 1)
                    r = tw / 2 + half + CHAIR_GAP
                    x = tpt[0] + r * math.cos(ang)
                    z = tpt[1] + r * math.sin(ang)
                    if _in_clear_zones(x, z, zones):
                        ring_i[gi] += 1  # this ring slot is blocked; try the next
                        continue
                    if any(math.hypot(x - opx, z - opz) < otw / 2 + half + 0.05
                           for (oid2, (opx, opz), otw, _t2) in table_pts if oid2 != tid):
                        ring_i[gi] += 1  # slot lands inside another table's footprint
                        continue
                    ring_i[gi] += 1
                    obj, oid = _new(it.type)
                    obj["position"] = {"x": round(x, 3), "y": 0.0, "z": round(z, 3)}
                    obj["rotation_deg"]["y"] = round((math.degrees(ang) + 180.0) % 360.0, 1)
                    obj["mount"] = {"anchor": "floor", "relation": "on",
                                    "offset_along": 0.0, "height": 0.0}
                    obj["parent_id"] = tid
                    obj["association"] = "furniture_set"
                    objects.append(obj)
                    placed_total += 1
                    progressed = True
                if not progressed:
                    break
            if placed_total < it.count:
                warnings.append(
                    f"placed {placed_total} of {it.count} {it.type}: "
                    f"count_per capacity around {len(usable)} table(s)"
                )
            if placed_total < it.count:
                warnings.append(
                    f"placed {placed_total} of {it.count} {it.type}: "
                    f"count_per capacity around {len(table_pts)} table(s)"
                )

    except _RoomFull:
        room_full = True
        warnings.append(
            f"room full at the {MAX_OBJECTS}-object schema cap; "
            "remaining requested items skipped"
        )

    # --- WB-037 R-3: post-solve distribution invariant ----------------------
    # Conservation first (R-3.1): every requested unit is placed or honestly
    # deferred - vanished units (the old flank truncation) surface in
    # needs_placement instead of disappearing silently.
    if not room_full:
        placed_by: dict[str, int] = {}
        for obj in objects:
            placed_by[obj["type"]] = placed_by.get(obj["type"], 0) + 1
        deferred_by: dict[str, int] = {}
        for np_entry in needs_placement:
            deferred_by[np_entry["type"]] = (
                deferred_by.get(np_entry["type"], 0) + np_entry["count"])
        for it in intent.items:
            got = placed_by.get(it.type, 0) + deferred_by.get(it.type, 0)
            if got < it.count:
                missing = it.count - got
                warnings.append(
                    f"{it.type}: {missing} requested unit(s) could not be "
                    f"placed (placed {placed_by.get(it.type, 0)}); moved to "
                    "needs-placement")
                _defer(it.type, missing, it.place or "unspecified",
                       "conservation check: units were lost in placement")
    # Geometry second (R-3.2/R-3.3): overlaps / apron intrusions are fix-up
    # re-allocated; unresolvable stacking raises instead of reaching the pane.
    _enforce_distribution(objects, lights, size, warnings)

    # WB-036 follow-up: independently placed chairs join the nearest table's
    # furniture_set so the drawio pane groups them (owner expectation).
    associate_furniture_sets(objects, records)

    # --- assemble -------------------------------------------------------------
    archetype = intent.archetype or "room"
    name = archetype.replace("_", " ").title()[:80]
    room_id = _safe_id(archetype, "generated_room")
    joined = (", ".join(intent.style) if intent.style else user_prompt)
    # #47.4: cut at a WORD boundary, never mid-word (the same class as the
    # STYLE_MAX bug — the hard [:500] chop swallowed a sentence's tail)
    if len(joined) > 500:
        joined = joined[:500].rsplit(" ", 1)[0] + " …"
    description = joined
    scene = {
        "schema_version": "1",
        "name": name or "Generated Scene",
        "description": description or name,
        "rooms": [{
            "id": room_id,
            "name": name or "Generated Room",
            "size": {"x": sx, "y": sy, "z": sz},
            "objects": objects,
            "lights": lights,
            "navmesh_hint": {"floor_y": 0.0, "walkable_area": "full_floor"},
        }],
        "player_spawn": {
            "position": {"x": 0.0, "y": 0.0, "z": sz / 2 - 1.2},
            "facing_deg": 0.0,
        },
    }
    return SolverResult(scene_dict=scene, warnings=warnings,
                        needs_placement=needs_placement)

