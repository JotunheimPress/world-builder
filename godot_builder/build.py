"""WB-010 host-side Godot builder: schema-v1 scene JSON -> Godot 4 ``.tscn``.

Pure Python — no Godot binary (spec §2, R-1/R-2). Mapping follows spec §4
(rooms, objects, collision, lights, spawn) and §4.4 / R-8 (builder-emitted
globals: preview camera, world environment, dim fill light). All tunables
are builder constants below — the LLM controls content, the builder
guarantees viewability; zero schema or grammar changes.

Environment contract (spec §3):
  * ``SCENE_INBOX``  (default ``data/scenes_inbox/``)  — watcher input
  * ``SCENE_OUTBOX`` (default ``data/scenes_outbox/``) — output root; each
    build writes ``<scene-id>/scene_001.tscn`` plus the consumed JSON as
    ``scene.json`` for provenance.
  * ``<scene-id>`` = ``<name-slug>-<UTC yyyymmdd-hhmmss>``.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple
from pydantic import ValidationError

from godot_builder.emit_tscn import (
    TscnBuilder,
    color_from_hex,
    fmt_float,
    sanitize_node_name,
    string_literal,
    transform3d,
    vec3,
)
from models.schema import Light, Room, SceneDescription, SceneObject
from engine.rules import get_rules
from godot_builder.placement import (
    ASSOCIATION_DEFAULT_CAPS,
    LIGHT_EMITTER_OFFSET,
    Blocker,
    clamp_light_position,
    clear_spawn,
    emitter_offset,
    rotated_half_extents,
    tangent_push_out,
    wall_tangent_place,
    zone_place_child,
)

logger = logging.getLogger(__name__)

# --- builder constants (spec §4 mapping + §4.4 / R-8 globals) ------------------
# WB-022 amendment 2 / Amendment 4 / Amendment 5: WB-027 Phase 1 (spec R-4)
# sources these from the rule records' `global` section (data/rules/seed.yaml);
# the GlobalRules model's defaults are the pre-Phase-1 hardcoded values, so a
# missing rule file yields identical behaviour.
_RULES_GLOBAL = get_rules().global_
WALL_THICKNESS = _RULES_GLOBAL.wall_thickness  # walls are boxes this thin along the touched axis

# Builder-neutral flat material colors (constants, not schema fields).
FLOOR_COLOR = "#8b6f47"  # wood brown
WALL_COLOR = "#c9c4b8"  # plaster
OBJECT_COLOR = "#b0a492"  # neutral tint for primitive scene objects
PLACEHOLDER_COLOR = "#7fd4a0"  # custom_model placeholder (D-2)
PLACEHOLDER_ALPHA = 0.45  # semi-transparent so WB-011 swaps are visible

EYE_HEIGHT = 1.6  # meters; preview camera above the spawn point (R-8)
AMBIENT_ENERGY = 0.3  # WorldEnvironment ambient from sky (R-8)
FILL_LIGHT_ENERGY = 0.2  # wb_fill_light, dim by design (R-8)
# Amendment 4: Godot defaults to 5 m — too short for wall sconces and
# hearth lights in real room proportions; 12 m covers any beta room.
LIGHT_RANGE = 12.0
# WB-022 amendment 2: wall mounts with a sill at or below this height are
# treated as floor-reaching (doors/archways) and snapped to y=0.
WALL_MOUNT_FLOOR_SNAP = _RULES_GLOBAL.wall_mount_floor_snap
# Amendment 4: automatic clearance pad for wall mounts that reach the
# floor (doors, hearths) — furniture is kept ~2 m away ("no tables next
# to the door"), the user's rule from the 154622 walkthrough.
DOOR_APRON = _RULES_GLOBAL.door_apron
# WB-034: types the solver mounts wall-backed (floor anchor, back edge at
# the wall face). Their apron pushes are constrained to the wall tangent.
WALL_BACKED_TYPES = frozenset({"fireplace", "hearth"})
# Amendment 4: embedded wall mounts must not be thicker than this (the
# 154622 door was a 1.5 m block; doors sit IN the wall like windows —
# prompt v8 teaches it, this clamp enforces it deterministically).
EMBEDDED_THICKNESS_MAX = _RULES_GLOBAL.embedded_thickness_max
# Amendment 5: ceiling-hanging fixtures never hang below this height —
# the 185751 chandelier (2.5 m drop in a 4 m room) walled off head-height
# space at the room center.
HANGING_MIN_BOTTOM = _RULES_GLOBAL.hanging_min_bottom


class _EffScale(NamedTuple):
    """Effective object scale after the amendment-4 thickness backstop."""

    x: float
    y: float
    z: float


def _effective_scale(obj: SceneObject, max_y: float | None = None) -> _EffScale:
    """Effective scale for geometry consumers (mount math, mesh sizing,
    resolver halves, zone blockers).

    Wall mounts (amendment 5): the LLM encodes the thin axis in *either*
    horizontal slot (world-aligned thinking — thin-in-x for east/west
    walls, thin-in-z for north/south), so reorder to (width = max, height,
    thickness = min): local x is the wall-tangent axis and local z is the
    wall normal for every anchor after the yaw remap, making both
    encodings equivalent.

    Embedded wall mounts (amendment 4) clamp thickness to
    ``EMBEDDED_THICKNESS_MAX``; adjacent mounts keep their protrusion.

    Ceiling hanging mounts (amendment 5) clamp height to ``max_y`` so a
    fixture never hangs into head-height space (bottom >= HANGING_MIN_BOTTOM)."""
    s = obj.scale
    if obj.mount is not None and obj.mount.anchor not in ("floor", "ceiling"):
        thin = min(s.x, s.z)
        wide = max(s.x, s.z)
        if obj.mount.relation == "embedded" and thin > EMBEDDED_THICKNESS_MAX:
            logger.warning(
                "embedded thickness clamp: %s thickness %.2f -> %.2f",
                obj.name, thin, EMBEDDED_THICKNESS_MAX,
            )
            thin = EMBEDDED_THICKNESS_MAX
        sy = s.y if max_y is None else min(s.y, max_y)
        return _EffScale(wide, sy, thin)
    sy = s.y if max_y is None else min(s.y, max_y)
    if max_y is not None and sy != s.y:
        logger.warning(
            "hanging drop clamp: %s scale.y %.2f -> %.2f (bottom >= %.2f)",
            obj.name, s.y, sy, HANGING_MIN_BOTTOM,
        )
    return _EffScale(s.x, sy, s.z)
# WB-023 amendment 3 (R-A1..R-A4) — placement feasibility constants.
ANGLE_SAMPLES = 24            # donut candidates per ring (R-A1)
SAMPLING_ESCALATION = 0.5     # outer-radius widening per retry (R-A1)
SAMPLING_MAX_ESCALATIONS = 2  # retries before push-out fallback (R-A1)
SPAWN_CLEARANCE_RADIUS = 0.4  # capsule footprint (R-A4)
SPAWN_RING_STEP = 0.25        # ring spacing in the relocation search (R-A4)
SPAWN_MAX_SEARCH = 4.0        # relocation search radius (R-A4)
LIGHT_EMITTER_OFFSET = 0.3    # wall-mounted emitter into open air (R-A3)
LIGHT_SHELL_MARGIN = 0.1      # containment margin for unmounted lights (R-A3)
FILL_LIGHT_EULER_DEG = (-30.0, -45.0, 0.0)  # "slightly angled"

# schema `collision` -> Godot 4 shape class (spec §4).
COLLISION_SHAPE_CLASS = {
    "box": "BoxShape3D",
    "cylinder": "CylinderShape3D",
    "sphere": "SphereShape3D",
    "mesh": "ConcavePolygonShape3D",  # placeholder box trimesh in phase 1
}


def unit_mesh_properties(primitive: str, scale: tuple[float, float, float]) -> dict[str, str]:
    """Properties for each Godot 4.4 primitive class at ``scale`` dimensions.

    The grammar enums are Godot class names by design (spec §4). Object
    ``scale`` is baked into the mesh size (not the node transform) so
    bodies never carry non-uniform scale (Godot warns and physics is
    unreliable in that case — spec amendment, A-2 finding).
    """
    sx, sy, sz = scale
    if primitive == "CubeMesh":
        return {"size": vec3(sx, sy, sz)}
    if primitive == "CylinderMesh":
        radius = fmt_float(0.5 * (sx + sz) / 2.0)  # circular in XZ
        return {"top_radius": radius, "bottom_radius": radius, "height": fmt_float(sy)}
    if primitive == "SphereMesh":
        return {
            "radius": fmt_float(0.5 * (sx + sz) / 2.0),
            "height": fmt_float(sy),
        }
    if primitive == "PlaneMesh":
        return {"size": f"Vector2({fmt_float(sx)}, {fmt_float(sz)})"}
    if primitive == "PrismMesh":
        return {"size": vec3(sx, sy, sz)}
    if primitive == "TorusMesh":
        # Ring lives in the XZ plane; vertical scale has no representation.
        inner = fmt_float(0.25 * (sx + sz) / 2.0)
        outer = fmt_float(0.5 * (sx + sz) / 2.0)
        return {"inner_radius": inner, "outer_radius": outer}
    raise ValueError(f"unsupported primitive mesh class: {primitive!r}")


def unit_shape_properties(
    collision: str, scale: tuple[float, float, float]
) -> dict[str, str]:
    """Shape properties matching a ``collision`` value at ``scale`` dimensions."""
    sx, sy, sz = scale
    if collision == "box":
        return {"size": vec3(sx, sy, sz)}
    if collision == "cylinder":
        return {
            "height": fmt_float(sy),
            "radius": fmt_float(0.5 * (sx + sz) / 2.0),
        }
    if collision == "sphere":
        return {
            "radius": fmt_float(0.5 * (sx + sz) / 2.0),
            "height": fmt_float(sy),
        }
    if collision == "mesh":
        # ConcavePolygonShape3D needs triangle data; emit a placeholder
        # box trimesh scaled to the object until real meshes arrive (WB-011).
        points = _unit_box_trimesh(scale)
        return {"data": "PackedVector3Array(" + ", ".join(fmt_float(p) for p in points) + ")"}
    raise ValueError(f"collision={collision!r} must not produce a shape (R-4)")


def _unit_box_trimesh(scale: tuple[float, float, float]) -> list[float]:
    """Flat corner list for a 12-triangle box scaled per axis (ConcavePolygonShape3D data)."""
    points: list[float] = []
    for axis in range(3):
        for sign in (1.0, -1.0):
            others = [i for i in range(3) if i != axis]
            quad: list[list[float]] = []
            for du, dv in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)):
                corner = [0.0, 0.0, 0.0]
                corner[axis] = sign * 0.5 * scale[axis]
                corner[others[0]] = du * scale[others[0]]
                corner[others[1]] = dv * scale[others[1]]
                quad.append(corner)
            for index in (0, 1, 2, 0, 2, 3):
                points.extend(quad[index])
    return points


# --- node emission helpers -----------------------------------------------------


class _NamePool:
    """Hands out unique sanitized node names within one build (parent paths
    in ``.tscn`` are name-based, so duplicates would resolve ambiguously)."""

    def __init__(self) -> None:
        self._used: set[str] = set()

    def unique(self, desired: str) -> str:
        base = sanitize_node_name(desired) or "Node"
        name = base
        suffix = 2
        while name in self._used:
            name = f"{base}_{suffix}"
            suffix += 1
        self._used.add(name)
        return name


def _room_nodes(
    builder: TscnBuilder,
    room: Room,
    parent: str,
    materials: dict[str, str],
    derived: dict[
        str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]
    ],
) -> None:
    """Emit the room node, floor PlaneMesh + four wall BoxMeshes (§4),
    then every scene_object and light beneath it.

    Placement already happened: ``derived`` comes from ``_placement_passes``
    in :func:`build_scene_text` (WB-023 A3) — this function only renders."""
    pool = _NamePool()
    room_node = pool.unique(room.id)
    builder.add_node(room_node, "Node3D", parent)
    room_path = f"{parent}/{room_node}"

    sx, sy, sz = room.size.x, room.size.y, room.size.z
    half_t = WALL_THICKNESS / 2.0

    floor_mesh = builder.add_sub_resource(
        "PlaneMesh",
        {
            "size": f"Vector2({fmt_float(sx)}, {fmt_float(sz)})",
            "material": materials["floor"],
        },
    )
    builder.add_node(
        pool.unique("Floor"),
        "MeshInstance3D",
        room_path,
        {"transform": transform3d((0.0, 0.0, 0.0)), "mesh": floor_mesh},
    )

    walls = (
        ("WallN", (sx, sy, WALL_THICKNESS), (0.0, sy / 2.0, -(sz / 2.0 + half_t))),
        ("WallS", (sx, sy, WALL_THICKNESS), (0.0, sy / 2.0, sz / 2.0 + half_t)),
        ("WallE", (WALL_THICKNESS, sy, sz), (sx / 2.0 + half_t, sy / 2.0, 0.0)),
        ("WallW", (WALL_THICKNESS, sy, sz), (-(sx / 2.0 + half_t), sy / 2.0, 0.0)),
    )
    for name, dims, origin in walls:
        mesh = builder.add_sub_resource(
            "BoxMesh", {"size": vec3(*dims), "material": materials["wall"]}
        )
        builder.add_node(
            pool.unique(name),
            "MeshInstance3D",
            room_path,
            {"transform": transform3d(origin), "mesh": mesh},
        )

    # R-9 (WB-020): room-shell collision — StaticBody3D + BoxShape3D for the
    # floor and each wall so a player rig can stand and be contained (D-4).
    # Builder constants, not schema fields; additive to the WB-010 output.
    floor_shape = builder.add_sub_resource(
        "BoxShape3D", {"size": vec3(sx, WALL_THICKNESS, sz)}
    )
    builder.add_node(
        pool.unique("FloorCollision"),
        "StaticBody3D",
        room_path,
        {"transform": transform3d((0.0, -WALL_THICKNESS / 2.0, 0.0))},
    )
    builder.add_node(
        pool.unique("CollisionShape3D"),
        "CollisionShape3D",
        f"{room_path}/FloorCollision",
        {"shape": floor_shape},
    )
    for name, dims, origin in walls:
        wall_shape = builder.add_sub_resource("BoxShape3D", {"size": vec3(*dims)})
        body_name = pool.unique(f"{name}Collision")
        builder.add_node(
            body_name,
            "StaticBody3D",
            room_path,
            {"transform": transform3d(origin)},
        )
        builder.add_node(
            pool.unique("CollisionShape3D"),
            "CollisionShape3D",
            f"{room_path}/{body_name}",
            {"shape": wall_shape},
        )

    # WB-022 §4.1 / WB-023 A3: all placement passes ran in build_scene_text
    # (before globals emission, so the spawn can be relocated); this loop
    # renders the derived state verbatim.
    for obj in room.objects:
        origin, euler, warns = derived[obj.id]
        for w in warns:
            logger.warning("placement: %s", w)
        _object_nodes(
            builder, obj, room_path, pool, materials, (origin, euler),
            room_size=(sx, sy, sz),
        )
    for light in room.lights:
        _light_nodes(builder, light, room_path, pool, (sx, sy, sz), derived)


# WB-022 §4 mount math -----------------------------------------------------------
#
# Wall planes use the builder's own shell geometry (WallN at z=-sz/2, etc.).
# Each entry: tangent axis index (0=x, 2=z), boundary coordinate, inward
# sign (+1 = room is toward +axis), and yaw such that the object's -Z
# forward faces the room interior (paintings/sconces show their front).
_MOUNT_WALLS = {
    # (tangent axis index, perpendicular axis, wall_sign, inward yaw_deg)
    # wall_sign: the signed wall-plane coordinate = wall_sign * span / 2
    "wall_north": (0, "z", -1.0, 180.0),  # z=-sz/2, faces +z
    "wall_south": (0, "z", +1.0, 0.0),    # z=+sz/2, faces -z
    "wall_east": (2, "x", +1.0, 90.0),    # x=+sx/2, faces -x
    "wall_west": (2, "x", -1.0, 270.0),   # x=-sx/2, faces +x
}


def _mount_transform(
    obj: SceneObject, room_size: tuple[float, float, float]
) -> tuple[tuple[float, float, float], tuple[float, float, float], list[str]]:
    """Derive (origin, euler_radians, warnings) for a mounted object (§4).

    Walls: position on the boundary plane (embedded straddles it, adjacent
    sits ``t/2`` inside), yaw facing inward, y = sill + height/2, tangent
    offset from ``offset_along`` — all clamped to fit (D-3) with warnings.
    Floor/ceiling: y derived, x/z and rotation from the LLM's free values.
    """
    sx, sy, sz = room_size
    m = obj.mount
    assert m is not None  # callers gate on this
    warnings: list[str] = []
    # Amendment 5: hanging fixtures never drop below HANGING_MIN_BOTTOM —
    # cap the object height so top-of-fixture minus height stays walkable.
    max_y = (
        sy - HANGING_MIN_BOTTOM
        if m.anchor == "ceiling" and sy > HANGING_MIN_BOTTOM
        else None
    )
    _eff = _effective_scale(obj, max_y=max_y)
    width, height, thick = _eff.x, _eff.y, _eff.z

    if m.anchor == "floor":  # relation=on: rests on the floor
        return (
            (obj.position.x, max(height / 2.0, 0.0), obj.position.z),
            (math.radians(obj.rotation_deg.x), math.radians(obj.rotation_deg.y),
             math.radians(obj.rotation_deg.z)),
            warnings,
        )
    if m.anchor == "ceiling":  # relation=hanging: top at sy - height
        center_y = sy - m.height - height / 2.0
        if center_y - height / 2.0 < HANGING_MIN_BOTTOM:
            warnings.append(
                f"{obj.id}: hanging mount below {HANGING_MIN_BOTTOM:.1f} m;"
                " clamped to floor clearance"
            )
            center_y = min(
                sy - height / 2.0, HANGING_MIN_BOTTOM + height / 2.0
            )
        return (
            (obj.position.x, center_y, obj.position.z),
            (math.radians(obj.rotation_deg.x), math.radians(obj.rotation_deg.y),
             math.radians(obj.rotation_deg.z)),
            warnings,
        )

    # Wall anchors: tangent axis, boundary plane, wall sign, inward yaw.
    tangent, axis, wall_sign, yaw_deg = _MOUNT_WALLS[m.anchor]
    span = sx if axis == "x" else sz
    boundary = wall_sign * span / 2.0  # signed plane coordinate

    # Along-the-wall offset, clamped so width stays within the wall span.
    offset = m.offset_along
    if abs(offset) + width / 2.0 > span / 2.0:
        clamped = math.copysign(max(span / 2.0 - width / 2.0, 0.0), offset)
        warnings.append(
            f"{obj.id}: offset_along {offset} exceeds wall span; clamped to {clamped}"
        )
        offset = clamped

    # Perpendicular coordinate: embedded straddles the plane, adjacent
    # sits flush against the inner face.
    if m.relation == "embedded":
        perp = boundary
    else:  # adjacent: sits flush against the inner face (toward -wall_sign)
        perp = boundary - wall_sign * thick / 2.0

    # Sill height: center y = sill + height/2, clamped into [h/2, sy - h/2].
    # Amendment 2 door rule: an object mounted barely above the floor is a
    # floor-reaching mount (doors, archways) whose LLM sill is a fumble —
    # snap the bottom face to the wall's bottom edge (y=0). Real sills
    # (windows ~0.8 m+) are far above the threshold and untouched.
    center_y = m.height + height / 2.0
    if 0.0 < m.height <= WALL_MOUNT_FLOOR_SNAP:
        warnings.append(
            f"{obj.id}: wall-mount sill {m.height} m within snap threshold; "
            "bottom clamped to floor level"
        )
        center_y = height / 2.0
    if center_y + height / 2.0 > sy:
        clamped_y = sy - height / 2.0
        warnings.append(
            f"{obj.id}: sill+height {m.height + height} exceeds ceiling; clamped"
        )
        center_y = clamped_y
    if center_y - height / 2.0 < 0.0:
        warnings.append(f"{obj.id}: sill below floor; clamped")
        center_y = height / 2.0

    x = offset if tangent == 0 else perp
    z = perp if tangent == 0 else offset
    yaw = math.radians(yaw_deg)
    return ((x, center_y, z), (0.0, yaw, 0.0), warnings)


def _derive_object_transforms(
    objects: list[SceneObject], room_size: tuple[float, float, float]
) -> dict[str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]]:
    """Pre-pass: per-object ``(origin, euler, warnings)`` — §4 mount math for
    mounted objects, the LLM's free placement otherwise (D-4)."""
    derived: dict[
        str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]
    ] = {}
    for obj in objects:
        if obj.mount is not None:
            derived[obj.id] = _mount_transform(obj, room_size)
        else:
            derived[obj.id] = (
                (obj.position.x, obj.position.y, obj.position.z),
                (
                    math.radians(obj.rotation_deg.x),
                    math.radians(obj.rotation_deg.y),
                    math.radians(obj.rotation_deg.z),
                ),
                [],
            )
    return derived


def _yaw_half_extents(
    scale: tuple[float, float, float], yaw_rad: float
) -> tuple[float, float]:
    """Half-extents of a yaw-rotated box projected on the world X/Z axes."""
    hw, hd = scale[0] / 2.0, scale[2] / 2.0
    c, s = abs(math.cos(yaw_rad)), abs(math.sin(yaw_rad))
    return c * hw + s * hd, s * hw + c * hd


def _enforce_association_caps(
    objects: list[SceneObject],
    derived: dict[
        str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]
    ],
) -> None:
    """WB-023 pass 2 (deterministic): associated children stay near their
    parent — closes the live-tavern chair-drift finding.

    * cap = child.max_distance if set, else the association kind's default
      (``ASSOCIATION_DEFAULT_CAPS``).
    * pull is horizontal-only (XZ), preserving the child's height and the
      parent->child direction: the child lands exactly ON the cap boundary.
    * wall/ceiling-mounted children are exempt — a decor_grouped sconce
      keeps its wall anchor (mount math wins over association pull).
    * runs BEFORE ``_resolve_overlaps`` so a pulled-in child that would
      still overlap the parent (cap < parent extent) gets pushed out by
      the normal clearance pass — the resolver owns non-penetration.
    Mutates origins in ``derived``; every pull appends a warning.
    """
    for obj in objects:
        if obj.parent_id is None or obj.association is None:
            continue
        if obj.parent_id not in derived:
            continue  # unreachable via R-1, kept defensive
        if (
            obj.mount is not None
            and obj.mount.anchor != "floor"
        ):
            continue  # wall/ceiling mounts are anchored — exempt
        cap = (
            obj.max_distance
            if obj.max_distance is not None
            else ASSOCIATION_DEFAULT_CAPS[obj.association]
        )
        (px, _, pz), _, _ = derived[obj.parent_id]
        (x, y, z), eul, warns = derived[obj.id]
        dx, dz = x - px, z - pz
        dist = math.hypot(dx, dz)
        if dist <= cap:
            continue  # dist == 0 (centered above parent) is legal: chandelier
        nx, nz = px + dx / dist * cap, pz + dz / dist * cap
        warns.append(
            f"pulled within {obj.association} cap of {obj.parent_id} "
            f"({dist:.2f} -> {cap:.2f} m)"
        )
        derived[obj.id] = ((nx, y, nz), eul, warns)


def _resolve_overlaps(
    objects: list[SceneObject],
    derived: dict[
        str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]
    ],
    room_size: tuple[float, float, float],
) -> None:
    """§4.1 pass 3 (deterministic): solids never interpenetrate each other
    or the room shell.

    * movers: solid objects that are unmounted or floor-mounted — they may
      be pushed/clamped.
    * causes: ALL solid objects (incl. wall/ceiling mounts, which push
      others but are never moved themselves).
    * ``collision == "none"`` decor never participates (rug under a table
      is wanted), and pushes only fire when Y intervals actually overlap
      (a sconce high on the wall must not shove a chair beneath it).
    Mutates origins in ``derived``; every adjustment appends a warning.
    """
    sx, sy, sz = room_size
    movers: list[SceneObject] = []
    causes: list[SceneObject] = []
    for obj in objects:
        if obj.collision == "none":
            continue
        causes.append(obj)
        if obj.mount is None or obj.mount.anchor == "floor":
            movers.append(obj)
    # Amendment 6: ceiling-hanging solids are clamped XZ-only — they are
    # never push-out movers (wall/ceiling placement is mount-math-owned)
    # but the 194849 chandelier hung half outside the shell.
    contain = list(movers)
    for obj in causes:
        if obj not in contain and (
            obj.mount is not None and obj.mount.anchor == "ceiling"
        ):
            contain.append(obj)

    def y_span(obj: SceneObject) -> tuple[float, float]:
        y = derived[obj.id][0][1]
        my = (
            sy - HANGING_MIN_BOTTOM
            if obj.mount is not None and obj.mount.anchor == "ceiling"
            else None
        )
        sy_eff = _effective_scale(obj, max_y=my).y
        return y - sy_eff / 2.0, y + sy_eff / 2.0

    # Pairwise push-out: when a mover overlaps a cause, the mover moves
    # along the axis of least penetration; between two movers the
    # LATER-listed one yields (earlier = placement priority).
    def _push_pairs() -> None:
        # WB-034: roles by MOVABILITY, not list order. The solver emits
        # wall-backed pieces (fireplaces) before wall fixtures, so a strict
        # forward scan made the hearth the cause and the door - which is
        # wall-anchored and never a mover - was skipped: the pair never
        # interacted and the hearth stayed blocking the door.
        for i, a in enumerate(causes):
            for b in causes[i + 1:]:
                a_mv, b_mv = a in movers, b in movers
                if a_mv and b_mv:
                    cause, mover = a, b          # earlier-listed yields
                elif b_mv:
                    cause, mover = a, b
                elif a_mv:
                    cause, mover = b, a
                else:
                    continue  # neither is movable (both wall/ceiling mounts)
                ca_lo, ca_hi = y_span(cause)
                mo_lo, mo_hi = y_span(mover)
                if ca_lo >= mo_hi or mo_lo >= ca_hi:
                    continue  # separated vertically — no interaction
                (ax, _, az), a_eul, _ = derived[cause.id]
                (bx, by, bz), b_eul, b_warns = derived[mover.id]
                # Amendment 2: each solid's clearance pads its own footprint —
                # "I cannot have objects inside of me" (defaults to 0.05 m).
                # Amendment 4: wall mounts that reach the floor (doors,
                # hearths) additionally claim a DOOR_APRON so furniture is
                # kept well clear of openings.
                cause_clr = cause.clearance
                if (
                    cause.mount is not None
                    and cause.mount.anchor not in ("floor", "ceiling")
                    and derived[cause.id][0][1] - cause.scale.y / 2.0
                    <= WALL_MOUNT_FLOOR_SNAP
                ):
                    cause_clr += DOOR_APRON
                # Amendment 5: pads derive from effective scale (thin-axis
                # reorder + embedded thickness clamp + hanging drop clamp),
                # not the raw schema scale.
                c_my = (
                    sy - HANGING_MIN_BOTTOM
                    if cause.mount is not None and cause.mount.anchor == "ceiling"
                    else None
                )
                m_my = (
                    sy - HANGING_MIN_BOTTOM
                    if mover.mount is not None and mover.mount.anchor == "ceiling"
                    else None
                )
                c_eff = _effective_scale(cause, max_y=c_my)
                m_eff = _effective_scale(mover, max_y=m_my)
                hax, haz = _yaw_half_extents((c_eff.x, c_eff.y, c_eff.z), a_eul[1])
                hbx, hbz = _yaw_half_extents((m_eff.x, m_eff.y, m_eff.z), b_eul[1])
                hax += cause_clr
                haz += cause_clr
                hbx += mover.clearance
                hbz += mover.clearance
                dx, dz = bx - ax, bz - az
                px = (hax + hbx) - abs(dx)
                pz = (haz + hbz) - abs(dz)
                if px <= 0.0 or pz <= 0.0:
                    continue  # separated on at least one axis — no 2D overlap
                nbx = ax + (hax + hbx) if dx >= 0 else ax - (hax + hbx)
                nbz = az + (haz + hbz) if dz >= 0 else az - (haz + hbz)
                # Amendment 4: shell-aware axis choice — prefer a push that
                # lands INSIDE the room; fall back to least-penetration only
                # when neither (or both) axes are feasible. Without this the
                # containment clamp below undoes the push (door/table case:
                # pushed along z to z=7.0 -> clamped back into the door).
                x_in = abs(nbx) + hbx <= sx / 2.0 + 1e-9
                z_in = abs(nbz) + hbz <= sz / 2.0 + 1e-9
                use_x = (x_in and not z_in) or (x_in == z_in and px <= pz)

                # WB-034: a WALL-BACKED floor piece (a hearth) pushed by a
                # floor-reaching wall mount (a door) must slide ALONG the
                # wall, not into the room - the hearth's whole point is its
                # wall. tangent_push_out (R-A2) lands it clear of the door's
                # apron AND this wall's other mounted fixtures (sconces),
                # which are collision-none and never push back on their own.
                cause_wall = (cause.mount.anchor
                              if cause.mount is not None
                              and str(cause.mount.anchor).startswith("wall")
                              else None)
                mover_wall = None
                # Wall-backed pieces only: the solver wall-backs fireplaces
                # (hearth alias) specifically - a generic table near a wall
                # keeps the regular shell-aware push.
                if (mover.mount is not None and mover.mount.anchor == "floor"
                        and mover.type in WALL_BACKED_TYPES):
                    bx_c, bz_c = bx, bz
                    if abs(bx_c) >= sx / 2.0 - 1.2:
                        mover_wall = "wall_west" if bx_c < 0 else "wall_east"
                    elif abs(bz_c) >= sz / 2.0 - 1.2:
                        mover_wall = "wall_north" if bz_c < 0 else "wall_south"
                if cause_wall is not None and mover_wall == cause_wall:
                    tangent_x = cause_wall in ("wall_north", "wall_south")
                    wall_len = sx if tangent_x else sz
                    desired = bx if tangent_x else bz
                    half = hbx if tangent_x else hbz
                    occupied = []
                    for o in objects:
                        if o.id in (cause.id, mover.id) or o.mount is None:
                            continue
                        if o.mount.anchor != cause_wall:
                            continue
                        (ox, _, oz), oeul, _ = derived[o.id]
                        oe = _effective_scale(o)
                        ohx, ohz = _yaw_half_extents((oe.x, oe.y, oe.z), oeul[1])
                        occupied.append((ox if tangent_x else oz,
                                         ohx if tangent_x else ohz))
                    # the cause's own apron claims its wall span too
                    ca, _, cz2 = derived[cause.id][0]
                    ca_eff = _effective_scale(cause)
                    ca_hx, ca_hz = _yaw_half_extents((ca_eff.x, ca_eff.y, ca_eff.z), derived[cause.id][1][1])
                    occupied.append((ca if tangent_x else cz2,
                                     (ca_hx if tangent_x else ca_hz) + DOOR_APRON))
                    new_along = tangent_push_out(desired, half, occupied,
                                                 wall_len / 2.0)
                    b_warns.append(
                        f"slid along {cause_wall} clear of {cause.id} "
                        f"({desired:.2f} -> {new_along:.2f})"
                    )
                    if tangent_x:
                        derived[mover.id] = ((new_along, by, bz), b_eul, b_warns)
                    else:
                        derived[mover.id] = ((bx, by, new_along), b_eul, b_warns)
                    continue

                if use_x:
                    b_warns.append(
                        f"pushed out of {cause.id} along x (dx {dx:.2f} -> "
                        f"{nbx - ax:.2f})"
                    )
                    derived[mover.id] = ((nbx, by, bz), b_eul, b_warns)
                else:
                    b_warns.append(
                        f"pushed out of {cause.id} along z (dz {dz:.2f} -> "
                        f"{nbz - az:.2f})"
                    )
                    derived[mover.id] = ((bx, by, nbz), b_eul, b_warns)

    # Room containment: floor-standing movers stay inside the inner shell
    # faces (R-9 wall planes) — closes the WB-010 through-wall carry-forward.
    # Amendment 6: ceiling-hanging mounts are included — the 194849
    # chandelier hung half-embedded in the south wall plane because
    # ceiling mounts were never clamped (Y stays owned by mount math).
    def _clamp_shell() -> None:
        for obj in contain:
            origin, euler, warns = derived[obj.id]
            my = (
                sy - HANGING_MIN_BOTTOM
                if obj.mount is not None and obj.mount.anchor == "ceiling"
                else None
            )
            _eff = _effective_scale(obj, max_y=my)
            hx, hz = _yaw_half_extents((_eff.x, _eff.y, _eff.z), euler[1])
            x, y, z = origin
            nx = min(max(x, -sx / 2.0 + hx), sx / 2.0 - hx)
            nz = min(max(z, -sz / 2.0 + hz), sz / 2.0 - hz)
            if (nx, nz) != (x, z):
                warns.append(
                    f"clamped into room bounds (x {x:.2f}->{nx:.2f}, z {z:.2f}->{nz:.2f})"
                )
                derived[obj.id] = ((nx, y, nz), euler, warns)

    # Amendment 6: two bounded sweeps. Sweep 1 = pushes then clamps; the
    # clamp can drag an object INTO a solid (the 194849 chair: LLM placed
    # it outside the shell, the clamp pulled it straight into a table) —
    # sweep 2 pushes those back out and re-clamps. Deterministic: the
    # shell-aware axis choice makes sweep 2 a no-op unless sweep 1's
    # clamp created a new overlap.
    for _sweep in (1, 2):
        _push_pairs()
        _clamp_shell()


def _object_nodes(
    builder: TscnBuilder,
    obj: SceneObject,
    room_path: str,
    pool: _NamePool,
    materials: dict[str, str],
    placement: tuple[
        tuple[float, float, float], tuple[float, float, float]
    ],
    room_size: tuple[float, float, float] = (8.0, 3.0, 8.0),
) -> None:
    """Emit one scene_object per spec §4: StaticBody3D (+mesh+collision
    children) or a bare MeshInstance3D when ``collision == "none"`` (R-4).
    ``custom_model`` objects carry ``wb_meshy_prompt`` metadata (D-2, R-5).
    WB-022: ``placement`` is the pre-derived ``(origin, euler)`` from
    ``_derive_object_transforms`` + ``_resolve_overlaps`` — mount math and
    push-out happen in the pre-pass, never here."""
    node_name = pool.unique(obj.name)
    my = (
        room_size[1] - HANGING_MIN_BOTTOM
        if obj.mount is not None and obj.mount.anchor == "ceiling"
        else None
    )
    scale = _effective_scale(obj, max_y=my)
    origin, euler = placement
    transform = transform3d(origin, euler)
    mesh = _mesh_for(builder, obj, materials, scale)
    props: dict[str, str] = {"transform": transform, "mesh": mesh}
    if obj.kind == "custom_model":
        props["metadata/wb_meshy_prompt"] = string_literal(obj.meshy_prompt or "")

    if obj.collision == "none":
        builder.add_node(node_name, "MeshInstance3D", room_path, props)
        return

    body_props = {"transform": transform}
    if obj.kind == "custom_model":
        body_props["metadata/wb_meshy_prompt"] = props["metadata/wb_meshy_prompt"]
    builder.add_node(node_name, "StaticBody3D", room_path, body_props)
    body_path = f"{room_path}/{node_name}"
    builder.add_node(
        pool.unique("MeshInstance3D"),
        "MeshInstance3D",
        body_path,
        {"mesh": mesh},
    )
    shape = builder.add_sub_resource(
        COLLISION_SHAPE_CLASS[obj.collision], unit_shape_properties(obj.collision, scale)
    )
    builder.add_node(
        pool.unique("CollisionShape3D"),
        "CollisionShape3D",
        body_path,
        {"shape": shape},
    )


def _mesh_for(
    builder: TscnBuilder,
    obj: SceneObject,
    materials: dict[str, str],
    scale: tuple[float, float, float],
) -> str:
    """Mesh sub-resource for an object: its primitive class at ``scale``
    dimensions, or the 1 m semi-transparent placeholder box for custom_model (D-2)."""
    if obj.kind == "primitive":
        assert obj.primitive is not None
        props = unit_mesh_properties(obj.primitive, scale)
        props["material"] = materials["object"]
        return builder.add_sub_resource(obj.primitive, props)
    return builder.add_sub_resource(
        "BoxMesh",
        {
            "size": vec3(*scale),  # scale baked: placeholder shows intended footprint
            "material": materials["placeholder"],
        },
    )


def _light_nodes(
    builder: TscnBuilder,
    light: Light,
    room_path: str,
    pool: _NamePool,
    room_size: tuple[float, float, float],
    derived: dict[
        str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]
    ],
) -> None:
    """Emit one light (§4): omni and LLM directional keep identity rotation
    (the schema has no direction field — the builder invents none); spots
    aim at the room center (D-3). Energy and color come from the schema.

    WB-023 R-A3: the emitted position honors ``parent_id`` (fixture
    following) and ``mount`` (surface math + inward emitter nudge); free
    lights are clamped inside the room shell — a light can never be
    emitted outside the room."""
    props = {
        "transform": _light_transform(light, room_size, derived),
        "light_energy": fmt_float(light.energy),
        "light_color": color_from_hex(light.color),
    }
    # Amendment 4: Godot's default range is 5 m — wall sconces sit ~6 m
    # from anything they should light, so their pools never rendered.
    if light.kind == "omni":
        props["omni_range"] = fmt_float(LIGHT_RANGE)
    elif light.kind == "spot":
        props["spot_range"] = fmt_float(LIGHT_RANGE)
    node_type = {
        "omni": "OmniLight3D",
        "spot": "SpotLight3D",
        "directional": "DirectionalLight3D",
    }[light.kind]
    builder.add_node(pool.unique(light.id), node_type, room_path, props)


LIGHT_EMITTER_RISE = 0.2  # emitter sits this far above a wall-mount's bottom edge


def _light_position(
    light: Light,
    room_size: tuple[float, float, float],
    derived: dict[
        str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]
    ],
) -> tuple[float, float, float]:
    """R-A3 emitter placement. Priority: ``parent_id`` (follow the fixture
    object's derived origin) > ``mount`` (surface math + inward emitter
    nudge) > free position clamped into the shell (a light can never be
    emitted outside the room)."""
    if light.parent_id is not None and light.parent_id in derived:
        return derived[light.parent_id][0]
    m = light.mount
    if m is not None:
        sx, sy, sz = room_size
        if m.anchor == "ceiling":
            raw = (
                light.position.x,
                max(0.3, sy - m.height - LIGHT_EMITTER_RISE),
                light.position.z,
            )
        elif m.anchor == "floor":
            # a floor-anchored emitter stands at its mount height above the
            # floor — the brazier's flame (WB-042 live-run finding: the wall
            # plane dict below has no "floor" and raised KeyError)
            raw = (light.position.x, m.height + LIGHT_EMITTER_RISE, light.position.z)
        else:
            plane = {
                "wall_north": -sz / 2,
                "wall_south": sz / 2,
                "wall_east": sx / 2,
                "wall_west": -sx / 2,
            }[m.anchor]
            y = m.height + LIGHT_EMITTER_RISE
            if m.anchor in ("wall_north", "wall_south"):
                raw = (m.offset_along, y, plane)
            else:
                raw = (plane, y, m.offset_along)
            raw = emitter_offset(raw, 0.0, m.anchor)[0]
        pos, moved = clamp_light_position(raw, room_size)
        if moved:
            logger.warning("light %s clamped into room shell", light.id)
        return pos
    pos, moved = clamp_light_position(
        (light.position.x, light.position.y, light.position.z), room_size
    )
    if moved:
        logger.warning("light %s clamped into room shell", light.id)
    return pos


def _light_transform(
    light: Light,
    room_size: tuple[float, float, float],
    derived: dict[
        str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]
    ],
) -> str:
    sy = room_size[1]
    pos = _light_position(light, room_size, derived)
    if light.kind != "spot":
        return transform3d(pos)
    # Spot -Z axis must point at the room center (D-3). The room is centered
    # on the origin (walls at ±size/2), so the center is (0, size.y/2, 0).
    # With YXZ Euler the forward vector is (-sin(y)cos(x), sin(x), -cos(y)cos(x)),
    # so x = asin(dy), y = atan2(-dx, -dz) on the normalized direction.
    dx, dy, dz = 0.0 - pos[0], sy / 2.0 - pos[1], 0.0 - pos[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length < 1e-9:
        return transform3d(pos)  # light sits at the center; nothing to aim at
    dx, dy, dz = dx / length, dy / length, dz / length
    pitch = math.asin(max(-1.0, min(1.0, dy)))
    yaw = math.atan2(-dx, -dz)
    return transform3d(pos, (pitch, yaw, 0.0))


def _globals_nodes(
    builder: TscnBuilder,
    scene: SceneDescription,
    spawn_override: tuple[tuple[float, float], bool] | None = None,
) -> None:
    """R-8 globals, all builder constants: preview Camera3D at the spawn
    (+EYE_HEIGHT, yaw = -facing_deg), WorldEnvironment with a procedural
    sky and modest ambient, and a dim builder-marked ``wb_fill_light``.

    ``spawn_override`` (WB-023 R-A4): (x, z) the spawn was relocated to by
    the clearance pass — the emitted Marker3D/Camera3D use it verbatim."""
    spawn = scene.player_spawn
    sx, sz = spawn.position.x, spawn.position.z
    if spawn_override is not None:
        sx, sz = spawn_override[0]
    yaw = -math.radians(spawn.facing_deg)
    builder.add_node(
        "PlayerSpawn",
        "Marker3D",
        ".",
        {
            "transform": transform3d(
                (sx, spawn.position.y, sz), (0.0, yaw, 0.0)
            )
        },
    )
    builder.add_node(
        "Camera3D",
        "Camera3D",
        ".",
        {
            "transform": transform3d(
                (sx, spawn.position.y + EYE_HEIGHT, sz),
                (0.0, yaw, 0.0),
            )
        },
    )
    builder.add_node(
        "WorldEnvironment",
        "WorldEnvironment",
        ".",
        {"environment": _environment_resource(builder)},
    )
    fill_euler = tuple(math.radians(a) for a in FILL_LIGHT_EULER_DEG)
    builder.add_node(
        "wb_fill_light",
        "DirectionalLight3D",
        ".",
        {
            "transform": transform3d((0.0, 10.0, 0.0), fill_euler),
            "light_energy": fmt_float(FILL_LIGHT_ENERGY),
            "light_color": color_from_hex("#ffffff"),
            "metadata/wb_builder_generated": "true",
        },
    )


def _environment_resource(builder: TscnBuilder) -> str:
    """ProceduralSkyMaterial -> Sky -> Environment chain (R-8)."""
    sky_material = builder.add_sub_resource("ProceduralSkyMaterial", {})
    sky = builder.add_sub_resource("Sky", {"sky_material": sky_material})
    return builder.add_sub_resource(
        "Environment",
        {
            "background_mode": "2",  # BG_SKY
            "sky": sky,
            "ambient_light_source": "3",  # AMBIENT_SOURCE_SKY
            "ambient_light_energy": fmt_float(AMBIENT_ENERGY),
        },
    )


def _shared_materials(builder: TscnBuilder) -> dict[str, str]:
    """Flat StandardMaterial3Ds every build reuses (§4): floor, wall, a
    neutral object tint, and the semi-transparent D-2 placeholder."""
    return {
        "floor": builder.add_sub_resource(
            "StandardMaterial3D", {"albedo_color": color_from_hex(FLOOR_COLOR)}
        ),
        "wall": builder.add_sub_resource(
            "StandardMaterial3D", {"albedo_color": color_from_hex(WALL_COLOR)}
        ),
        "object": builder.add_sub_resource(
            "StandardMaterial3D", {"albedo_color": color_from_hex(OBJECT_COLOR)}
        ),
        "placeholder": builder.add_sub_resource(
            "StandardMaterial3D",
            {
                "albedo_color": color_from_hex(PLACEHOLDER_COLOR, PLACEHOLDER_ALPHA),
                "transparency": "1",  # TRANSPARENCY_ALPHA
            },
        ),
    }


# --- top-level build -----------------------------------------------------------


class BuildError(Exception):
    """Raised when a scene JSON cannot be validated or written (R-1)."""


def make_scene_id(name: str, arrival: datetime) -> str:
    """``<name-slug>-<UTC yyyymmdd-hhmmss>`` (spec §3); arrival is UTC-normalized."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "scene"
    stamp = arrival.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{slug}-{stamp}"


def _placement_passes(
    scene: SceneDescription,
) -> tuple[
    dict[str, tuple[tuple[float, float, float], tuple[float, float, float], list[str]]],
    tuple[tuple[float, float], bool] | None,
]:
    """WB-023 Amendment 3 orchestrator (R-A1..R-A4).

    Order: derive (§4 mount math) -> R-A2 same-wall tangent separation ->
    R-A1 association-zone child placement -> association caps (pass 2) ->
    overlap resolution (pass 3) -> R-A4 spawn clearance.

    Returns ``(derived, spawn_override)``; the emission functions only
    render what this function decided.
    """
    room = scene.rooms[0]
    room_size = (room.size.x, room.size.y, room.size.z)
    objects = room.objects
    derived = _derive_object_transforms(objects, room_size)

    def half_xz(obj: SceneObject) -> tuple[float, float]:
        yaw = derived[obj.id][1][1]
        my = (
            room_size[1] - HANGING_MIN_BOTTOM
            if obj.mount is not None and obj.mount.anchor == "ceiling"
            else None
        )
        _eff = _effective_scale(obj, max_y=my)
        return rotated_half_extents(
            (_eff.x / 2.0, _eff.y / 2.0, _eff.z / 2.0), yaw
        )

    def blocker_of(obj: SceneObject) -> Blocker:
        hx, hz = half_xz(obj)
        c = obj.clearance
        return (
            (derived[obj.id][0][0], derived[obj.id][0][2]),
            hx + c,
            hz + c,
        )

    # R-A2: wall-mounted objects never share a slot on the same wall.
    wall_limit = {
        "wall_north": room_size[0],
        "wall_south": room_size[0],
        "wall_east": room_size[2],
        "wall_west": room_size[2],
    }
    per_wall: dict[str, list[SceneObject]] = {}
    for obj in objects:
        if obj.mount is None or obj.mount.anchor not in wall_limit:
            continue
        if obj.collision == "none":
            # Amendment 6: collision-none decor never occupies wall slots
            # and never gets shifted — the 194849 "Sconce Light" objects
            # (meant to sit exactly ON their sconces) were nudged 0.3 m
            # by slot competition.
            continue
        per_wall.setdefault(obj.mount.anchor, []).append(obj)
    for anchor, group in per_wall.items():
        axis = 0 if anchor in ("wall_north", "wall_south") else 2
        occupied: list[tuple[float, float]] = []
        for obj in group:
            origin = list(derived[obj.id][0])
            along = origin[axis]
            half_along = half_xz(obj)[0 if axis == 0 else 1]
            placed = wall_tangent_place(
                along, half_along, wall_limit[anchor], occupied
            )
            if placed is None:
                logger.warning(
                    "wall-tangent: no free slot for %s on %s — left in place",
                    obj.name,
                    anchor,
                )
                occupied.append((along, half_along))
                continue
            center, shift = placed
            occupied.append((center, half_along))
            if shift:
                origin[axis] = center
                derived[obj.id] = (
                    tuple(origin),
                    derived[obj.id][1],
                    derived[obj.id][2],
                )
                logger.warning(
                    "wall-tangent: %s shifted %.2f m on %s",
                    obj.name, shift, anchor,
                )

    # R-A1: associated children land inside their parent's feasibility
    # donut (never inside a solid, the parent, or the spawn footprint).
    by_id = {obj.id: obj for obj in objects}
    solids = [o for o in objects if o.collision != "none"]
    claimed: list[Blocker] = []
    for obj in objects:
        if obj.parent_id is None:
            continue
        if obj.mount is not None and obj.mount.anchor != "floor":
            continue  # wall/ceiling mounts win — mount math owns them
        parent = by_id[obj.parent_id]
        blockers = [
            blocker_of(o) for o in solids if o.id not in (obj.id, parent.id)
        ]
        cap = (
            obj.max_distance
            if obj.max_distance is not None
            else ASSOCIATION_DEFAULT_CAPS[obj.association]
        )
        spot = zone_place_child(
            (derived[obj.id][0][0], derived[obj.id][0][2]),
            (derived[parent.id][0][0], derived[parent.id][0][2]),
            half_xz(parent),
            half_xz(obj),
            parent.clearance,
            cap,
            room_size,
            blockers,
            claimed,
            (scene.player_spawn.position.x, scene.player_spawn.position.z),
        )
        if spot is None:
            logger.warning(
                "association zone: no feasible spot for %s near %s — "
                "falling back to cap/resolve passes",
                obj.name, parent.name,
            )
            continue
        origin = list(derived[obj.id][0])
        origin[0], origin[2] = spot
        derived[obj.id] = (
            tuple(origin),
            derived[obj.id][1],
            derived[obj.id][2],
        )
        claimed.append((spot, *half_xz(obj)))

    _enforce_association_caps(objects, derived)
    _resolve_overlaps(objects, derived, room_size)

    # R-A4: the player never materializes inside a solid.
    spawn_pt, moved = clear_spawn(
        (scene.player_spawn.position.x, scene.player_spawn.position.z),
        room_size,
        [blocker_of(o) for o in solids],
    )
    if moved:
        logger.warning(
            "spawn relocated to (%.2f, %.2f) — original overlapped a solid",
            spawn_pt[0], spawn_pt[1],
        )
    return derived, (spawn_pt, moved)


def build_scene_text(scene: SceneDescription) -> str:
    """Emit the full format-3 scene text for a validated schema-v1 scene.

    Layout: root (description + navmesh_hint metadata) -> R-8 globals ->
    the single beta room shell with its objects and lights."""
    builder = TscnBuilder()
    materials = _shared_materials(builder)

    hint = scene.rooms[0].navmesh_hint
    builder.add_node(
        sanitize_node_name(scene.name),
        "Node3D",
        properties={
            "metadata/description": string_literal(scene.description),
            "metadata/wb_navmesh_hint": (
                '{"floor_y": '
                + fmt_float(hint.floor_y)
                + ', "walkable_area": '
                + string_literal(hint.walkable_area)
                + "}"
            ),
        },
    )

    derived, spawn_override = _placement_passes(scene)

    _globals_nodes(builder, scene, spawn_override)
    _room_nodes(builder, scene.rooms[0], ".", materials, derived)
    return builder.render()


def build_json(json_text: str, arrival: datetime, outbox: Path) -> Path:
    """Validate schema-v1 JSON, build, and write the outbox layout (§3).

    Returns the per-scene directory ``<outbox>/<scene-id>/`` containing
    ``scene_001.tscn`` and the consumed JSON as ``scene.json`` for
    provenance. Raises :class:`BuildError` (writing nothing) when
    validation fails (R-1).
    """
    try:
        scene = SceneDescription.model_validate_json(json_text)
    except ValidationError as exc:
        raise BuildError(f"schema-v1 validation failed: {exc}") from exc

    scene_id = make_scene_id(scene.name, arrival)
    scene_dir = outbox / scene_id
    scene_dir.mkdir(parents=True, exist_ok=True)
    (scene_dir / "scene_001.tscn").write_text(
        build_scene_text(scene), encoding="utf-8"
    )
    (scene_dir / "scene.json").write_text(json_text, encoding="utf-8")
    return scene_dir


