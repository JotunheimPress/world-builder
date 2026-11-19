"""WB-023 amendment 3 — placement feasibility passes (R-A1..R-A4).

Pure geometry module: plain data in, plain data out. No pydantic, no
imports from build.py — build.py *wires* these passes; this module owns
the math. That separation is deliberate (WB-024 modularity standard):
small, unit-testable, safe to edit under compaction.

Placement record convention (matches build.py):
    dict[object_id -> ((x, y, z), (rx, ry, rz), [warning_str, ...])]

Blockers (solid footprints) are pre-computed (center_xz, half_x, half_z)
tuples with yaw already applied, so nothing here needs object metadata.
"""

from __future__ import annotations

import math

from engine.rules import get_rules  # WB-027 spec R-4 (no build.py import)

# Constants duplicated from build.py's committed block so this module
# stays import-standalone; test_grammar_binding asserts they match.
ANGLE_SAMPLES = 24            # donut candidates per ring (R-A1)
SAMPLING_ESCALATION = 0.5     # outer-radius widening per retry (R-A1)
SAMPLING_MAX_ESCALATIONS = 2  # retries before push-out fallback (R-A1)
SPAWN_CLEARANCE_RADIUS = 0.4  # capsule footprint (R-A4)
SPAWN_RING_STEP = 0.25        # ring spacing in the relocation search (R-A4)
SPAWN_MAX_SEARCH = 4.0        # relocation search radius (R-A4)

# R-A1: association caps when the child declares no explicit max_distance
# (WB-023 spec D-3: per-type defaults, LLM may override per object).
# WB-023: default parent-child distance caps per association kind (R-5);
# a child's explicit max_distance overrides its kind default.
# WB-027 spec R-4: sourced from the rule records (seed `global` section);
# the GlobalRules defaults equal the pre-Phase-1 hardcoded values.
ASSOCIATION_DEFAULT_CAPS = get_rules().global_.association_default_caps
LIGHT_EMITTER_OFFSET = 0.3    # wall-mounted emitter into open air (R-A3)
LIGHT_SHELL_MARGIN = 0.1      # containment margin for unmounted lights (R-A3)

# R-A2: candidate spacing along a wall's tangent axis (meters).
TANGENT_STEP = 0.25

Vec3 = tuple[float, float, float]
Blocker = tuple[tuple[float, float], float, float]  # ((cx, cz), half_x, half_z)


# --------------------------------------------------------------------------
# shared geometry
# --------------------------------------------------------------------------

def _snap(v: float) -> float:
    """Zero out float noise so emitted origins stay clean (3.06e-17 -> 0)."""
    return 0.0 if abs(v) < 1e-9 else v


def rotated_half_extents(half: Vec3, yaw_rad: float) -> tuple[float, float]:
    """XZ half-extents of a box after yaw rotation (AABB approximation)."""
    c, s = abs(math.cos(yaw_rad)), abs(math.sin(yaw_rad))
    return c * half[0] + s * half[2], s * half[0] + c * half[2]


def xz_overlap(
    a: tuple[float, float], ah: tuple[float, float],
    b: tuple[float, float], bh: tuple[float, float],
) -> bool:
    """True if two axis-aligned XZ footprints intersect."""
    return (abs(a[0] - b[0]) < ah[0] + bh[0]
            and abs(a[1] - b[1]) < ah[1] + bh[1])


def inside_shell(
    pos: tuple[float, float], half: tuple[float, float], room_size: Vec3,
) -> bool:
    """Footprint fully inside the room's inner XZ shell."""
    return (abs(pos[0]) + half[0] <= room_size[0] / 2
            and abs(pos[1]) + half[1] <= room_size[2] / 2)


def push_out_xz(
    pos: tuple[float, float], half: tuple[float, float],
    blocker_c: tuple[float, float], blocker_h: tuple[float, float],
) -> tuple[float, float]:
    """Minimal-translation push of `pos` out of one blocker (XZ only)."""
    dx = pos[0] - blocker_c[0]
    dz = pos[1] - blocker_c[1]
    px = (blocker_h[0] + half[0]) - abs(dx)
    pz = (blocker_h[1] + half[1]) - abs(dz)
    if px <= 0 or pz <= 0:
        return pos  # no penetration on this pair
    if px <= pz:
        return (blocker_c[0] + math.copysign(px, dx or 1.0), pos[1])
    return (pos[0], blocker_c[1] + math.copysign(pz, dz or 1.0))


# --------------------------------------------------------------------------
# R-A1 — association-zone child placement (donut sampling)
# --------------------------------------------------------------------------

def _child_feasible(
    cand: tuple[float, float], child_half: tuple[float, float],
    room_size: Vec3, parent_c: tuple[float, float], parent_h: tuple[float, float],
    blockers: list[Blocker], claimed: list[Blocker], spawn_c: tuple[float, float],
) -> bool:
    """All four R-A1 feasibility checks for one candidate point."""
    if not inside_shell(cand, child_half, room_size):
        return False
    if xz_overlap(cand, child_half, parent_c, parent_h):
        return False
    for bc, bhx, bhz in blockers:
        if xz_overlap(cand, child_half, bc, (bhx, bhz)):
            return False
    for bc, bhx, bhz in claimed:
        if xz_overlap(cand, child_half, bc, (bhx, bhz)):
            return False
    return not xz_overlap(
        cand, child_half, spawn_c, (SPAWN_CLEARANCE_RADIUS, SPAWN_CLEARANCE_RADIUS)
    )


def zone_place_child(
    desired: tuple[float, float],
    parent_c: tuple[float, float], parent_half_xz: tuple[float, float],
    child_half_xz: tuple[float, float],
    min_radius: float, max_radius: float,
    room_size: Vec3, blockers: list[Blocker],
    claimed: list[Blocker], spawn_c: tuple[float, float],
) -> tuple[float, float] | None:
    """R-A1: first feasible donut candidate nearest `desired`.

    Returns the chosen (x, z) or None when every escalation fails (caller
    falls back to push-out). Candidates are evaluated nearest-intent-first
    so the result is deterministic.
    """
    parent_r = math.hypot(parent_half_xz[0], parent_half_xz[1])
    outer = max_radius
    for _ in range(SAMPLING_MAX_ESCALATIONS + 1):
        cands: list[tuple[float, tuple[float, float]]] = []
        for i in range(ANGLE_SAMPLES):
            ang = 2 * math.pi * i / ANGLE_SAMPLES
            for frac in (0.0, 0.35, 0.7, 1.0):
                r = parent_r + min_radius + (outer - min_radius) * frac
                if r < parent_r + min_radius:
                    r = parent_r + min_radius
                cands.append((
                    math.hypot(desired[0] - (parent_c[0] + r * math.sin(ang)),
                               desired[1] - (parent_c[1] + r * math.cos(ang))),
                    (_snap(parent_c[0] + r * math.sin(ang)),
                     _snap(parent_c[1] + r * math.cos(ang))),
                ))
        cands.sort(key=lambda t: t[0])
        for _, cand in cands:
            if _child_feasible(cand, child_half_xz, room_size, parent_c,
                               parent_half_xz, blockers, claimed, spawn_c):
                return cand
        outer += SAMPLING_ESCALATION
    return None


# --------------------------------------------------------------------------
# R-A2 — wall-tangent zones (mounted-vs-mounted separation)
# --------------------------------------------------------------------------

def wall_tangent_place(
    desired_along: float, half_along: float, wall_tangent_limit: float,
    occupied: list[tuple[float, float]],  # (center_along, half_along) on this wall
) -> tuple[float, float] | None:
    """R-A2: pick a slot on the wall's tangent axis nearest `desired_along`.

    Feasibility: inside the wall's tangent span and no interval overlap with
    anything already mounted on the *same* wall. Returns (center_along,
    shift_applied) or None (caller falls back to push-out along the tangent).
    """
    limit = wall_tangent_limit - half_along
    if limit < 0:
        return None  # object wider than the wall — unsalvageable here

    def feasible(c: float) -> bool:
        return all(abs(c - oc) >= oa + half_along for oc, oa in occupied)

    if feasible(desired_along):
        return (desired_along, 0.0)

    # walk outward from the desired position in TANGENT_STEP increments
    step = max(TANGENT_STEP, 2 * half_along)
    n = int(math.ceil(limit / step)) + 1
    for k in range(1, n + 1):
        for cand in (desired_along + k * step, desired_along - k * step):
            cand = max(-limit, min(limit, cand))
            if feasible(cand):
                return (cand, abs(cand - desired_along))
    return None


def tangent_push_out(
    desired_along: float, half_along: float,
    occupied: list[tuple[float, float]], wall_tangent_limit: float,
) -> float:
    """R-A2 fallback: minimal shift clearing the nearest conflicting slot."""
    pos = desired_along
    for oc, oa in sorted(occupied, key=lambda t: abs(t[0] - pos)):
        pen = (oa + half_along) - abs(pos - oc)
        if pen > 0:
            pos = oc + math.copysign(oa + half_along, (pos - oc) or 1.0)
    return max(-(wall_tangent_limit - half_along),
               min(wall_tangent_limit - half_along, pos))


# --------------------------------------------------------------------------
# R-A3 — light containment + emitter offset
# --------------------------------------------------------------------------

def clamp_light_position(pos: Vec3, room_size: Vec3) -> tuple[Vec3, bool]:
    """Clamp a light into the room's inner shell (lights are non-physical
    but may never be emitted outside the room). Returns (position, moved)."""
    mx = max(room_size[0] / 2 - LIGHT_SHELL_MARGIN, 0.0)
    mz = max(room_size[2] / 2 - LIGHT_SHELL_MARGIN, 0.0)
    my = max(room_size[1] - LIGHT_SHELL_MARGIN, 0.0)
    clamped = (
        max(-mx, min(mx, pos[0])),
        max(0.05, min(my, pos[1])),
        max(-mz, min(mz, pos[2])),
    )
    moved = any(abs(a - b) > 1e-9 for a, b in zip(clamped, pos))
    return clamped, moved


def emitter_offset(
    origin: Vec3, yaw_rad: float, anchor: str,
) -> tuple[Vec3, float]:
    """R-A3: push a wall-mounted light emitter LIGHT_EMITTER_OFFSET into the
    room so it sits in open air, not inside the fixture mesh. Ceiling mounts
    (anchor == "ceiling") are returned unchanged. Returns (origin, yaw)."""
    if anchor == "ceiling":
        return origin, yaw_rad
    inward = {  # direction from wall into room, per anchor
        "wall_north": (0.0, LIGHT_EMITTER_OFFSET),
        "wall_south": (0.0, -LIGHT_EMITTER_OFFSET),
        "wall_east": (-LIGHT_EMITTER_OFFSET, 0.0),
        "wall_west": (LIGHT_EMITTER_OFFSET, 0.0),
    }.get(anchor, (0.0, 0.0))
    return (origin[0] + inward[0], origin[1], origin[2] + inward[1]), yaw_rad


# --------------------------------------------------------------------------
# R-A4 — PlayerSpawn clearance
# --------------------------------------------------------------------------

def clear_spawn(
    spawn_c: tuple[float, float], room_size: Vec3, blockers: list[Blocker],
) -> tuple[tuple[float, float], bool]:
    """Relocate the spawn footprint out of any solid. Rings every
    SPAWN_RING_STEP to SPAWN_MAX_SEARCH, 8 directions, nearest-first.
    Returns (point, moved). Never fails: worst case clamps inside the shell."""
    sx, sz = room_size[0] / 2, room_size[2] / 2
    margin = SPAWN_CLEARANCE_RADIUS

    def legal(p: tuple[float, float]) -> bool:
        if not (abs(p[0]) + margin <= sx and abs(p[1]) + margin <= sz):
            return False
        return all(
            math.hypot(p[0] - bc[0], p[1] - bc[1])
            >= math.hypot(bhx, bhz) + margin
            for bc, bhx, bhz in blockers
        )

    if legal(spawn_c):
        return spawn_c, False
    max_ring = int(SPAWN_MAX_SEARCH / SPAWN_RING_STEP)
    for ring in range(1, max_ring + 1):
        r = ring * SPAWN_RING_STEP
        for k in range(8):
            ang = math.pi / 4 * k
            cand = (_snap(spawn_c[0] + r * math.cos(ang)),
                    _snap(spawn_c[1] + r * math.sin(ang)))
            cand = (max(-sx + margin, min(sx - margin, cand[0])),
                    max(-sz + margin, min(sz - margin, cand[1])))
            if legal(cand):
                return cand, True
    return spawn_c, True  # shell-clamped fallback; caller logs the warning

