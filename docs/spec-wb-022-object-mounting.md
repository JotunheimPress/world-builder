# WB-022 — Object Mounting: Surface-Anchored Placement

**Status:** APPROVED (design discussed 2026-11-17, all decisions closed)
**Depends on:** WB-008 (schema), WB-009 (prompt/engine), WB-010 (builder)
**Coordinates with:** WB-016 (multi-room superset — must fold `mount` in additively)

## 1. Purpose

With a limited local LLM (Qwen3.5-9B) as scene generator, anything the model
must compute geometrically is a failure source. Live evidence (both
`fantasy-tavern-common-room` builds, 2026-11-17): windows emitted as
flat horizontal pancakes (`scale.y=0.15` — thin axis on height), windows
rotated parallel to the wrong walls, and wall guesses 1.5 m off the actual
wall plane. One build got a window perfect; compliance is luck.

This feature moves mounting geometry from the LLM to the code, following the
pattern already proven by WB-010 D-2 (placeholder boxes) and D-3
(spot auto-aim): **the LLM declares intent (relationships), the code owns
transforms.** The LLM tags an object with an anchor surface and a relation;
the builder computes position and rotation deterministically so that, e.g., a
window's plane is *guaranteed by construction* to be parallel to and embedded
in its wall.

## 2. Deliverables

1. `models/schema.py` — optional `mount: MountSpec | None` on `SceneObject`
   (see §3); additive; old scene JSON validates and builds unchanged.
2. `engine/grammar.py` — `sceneObject` rule gains a nullable `mount` field
   (hand-edited, eye-reviewable; binding test updated).
3. `engine/prompt_builder.py` — prompt v3 teaches the mount vocabulary, the
   mounted scale convention, and the zeroed-position convention (P-2 notes).
4. `godot_builder/build.py` — mount math per §4 (derive + override, clamp).
5. Tests: schema validation, grammar binding, builder transform math,
   back-compat fixture, all-anchor mount fixture.

## 3. Schema addition (D-1, D-2, D-4)

```python
class MountSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    anchor: Literal["wall_north", "wall_south", "wall_east",
                    "wall_west", "floor", "ceiling"]
    relation: Literal["embedded", "adjacent", "on", "hanging"]
    offset_along: float = 0.0   # signed meters along the wall from its center
    height: float = 0.0         # sill height (walls) / drop distance (ceiling)
```

Closed decisions:

- **D-1 — Anchors are surfaces only** (walls, floor, ceiling). Beta rooms are
  centered at origin, so surfaces are derivable from `room.size`.
  Object-to-object anchoring (lamp on table) is deferred to WB-016.
- **D-2 — Relation set:** `embedded` (centered on the wall plane, straddles
  it — windows, doors), `adjacent` (inner face flush against the wall inner
  face — shelves, sconces, paintings), `on` (rests on floor), `hanging`
  (drops from ceiling). `embedded`/`adjacent` are valid only with wall
  anchors; `on` only with `floor`; `hanging` only with `ceiling` (model
  validator enforces).
- **D-3 — Clamp-to-fit:** out-of-bounds mounts (object wider than its wall,
  sill + height above the ceiling, offset beyond the wall span) are clamped
  to fit and logged as warnings — never rejected, never silently broken
  scenes. Keeps scenes buildable and repair rounds parse-only (WB-009 D-2).
- **D-4 — Back-compat:** field is optional; `schema_version` stays `"1"`;
  unmounted objects take today's exact code path.

Mounted-object conventions (taught in prompt v3, honored by builder):

- `scale` for a mounted object means `{width, height, thickness}` in the
  wall-local frame — the builder rotates so thickness meets the wall normal.
- `rotation_deg` is **derived** for wall-mounted objects: the LLM should emit
  zeros (prompt instruction); the builder overrides regardless.
- `position` is **derived** for wall-mounted objects (zeros in prompt);
  for `floor`/`ceiling` anchors, `position.x`/`position.z` ARE honored
  (in-plane placement) — only `y` is derived. One field, no duplication.
- `mount` applies to objects only, never lights (beta).

## 4. Builder mount math (R-4)

Room boundaries: walls centered on planes x=±size.x/2 and z=±size.z/2
(inner faces flush at the boundary, per WB-010 R-9 shell). Per anchor:

| Anchor | Embedded center | Adjacent center | Yaw |
|---|---|---|---|
| wall_north (z=-sz/2) | z=-sz/2 | z=-sz/2+t/2 | 180 |
| wall_south (z=+sz/2) | z=+sz/2 | z=+sz/2-t/2 | 0 |
| wall_east (x=+sx/2) | x=+sx/2 | x=+sx/2-t/2 | 90 |
| wall_west (x=-sx/2) | x=-sx/2 | x=-sx/2+t/2 | 270 |

(Signs and yaws corrected 2026-11-17: the shell emits WallN at z=-sz/2;
`_MOUNT_WALLS` in `godot_builder/build.py` is authoritative.)

where `t` = mounted thickness (scale.z). Height: center y = sill + scale.y/2.
Width runs along the wall tangent; `offset_along` shifts along it, clamped
so the object stays within the wall span (D-3). `floor/on`: y=scale.y/2,
x/z from `position`. `ceiling/hanging`: top at size.y−height, x/z from
`position`. Wall-span and ceiling-height clamps emit warnings.

## 4.1 Placement resolution pass (amendment 2026-11-17)

Live-tavern A-2 findings: doors floated (LLM treated `height` as a window
sill), furniture floated (furniture skipped `mount` entirely and rode the
free-placement path), and chairs interpenetrated tables. Resolution, in
priority order (offload from the LLM wherever deterministic math suffices):

1. **Height semantics (unchanged math, clarified contract):** `height` is
   ALWAYS the distance from the anchor surface to the object's BOTTOM face
   (`hanging`: to its TOP face). Prompt v4 carries a per-type table:
   doors 0, windows 0.8-1.5 (sill), paintings/sconces 1.5-2.0. Builder
   clamps bottom >= 0 with a warning (already implemented).
2. **Furniture mounts the floor (prompt v4):** tables, chairs, beds,
   shelves, crates - anything that stands on the floor - MUST emit
   `mount: {anchor: floor, relation: on}`. Builder derives y=scale.y/2
   (rests exactly on the floor) and honors position.x/z. Free-placed
   objects remain supported for back-compat but the prompt steers away.
3. **Non-interpenetration pass (new, deterministic):** after all mount
   transforms are derived, the builder computes axis-aligned bounding
   boxes (yaw-aware extents) for every SOLID object (`collision != none`):
   - **object vs object:** overlap => the LATER-listed object is pushed
     out along the minimal horizontal translation (earlier list position
     = placement priority).
   - **object vs room:** floor-standing solids are clamped fully inside
     the inner shell faces (R-9 wall planes) with warnings. This also
     closes the WB-010 "desk through the wall" carry-forward.
   - **exemptions:** wall/ceiling-mounted objects are never moved (the
     mount guarantee outranks overlap), and they are exempt as overlap
     CAUSES only vs their own anchor wall; `collision: none` decor
     (rugs under tables are wanted) never participates.
   - every push/clamp logs a warning line (diagnosable, never fatal).

No schema or grammar change (same `mount` field, clarified semantics).
Prompt version bumps to `wb022-mount-4`.

## 4.2 Amendment 2 (2026-11-17, second live-tavern pass) -------------------

Live-tavern round 2 found: chairs still partly inside one table (minimal-
translation push-out is exact, no margin), and doors still floating (LLM
ignored the per-type height table). Two deterministic fixes:

1. **`clearance` field (schema + grammar):** every `SceneObject` gains
   `clearance: float = 0.05` (0.0–1.0 m) — "my footprint includes a buffer
   that other solids must honor." The resolution pass pads each solid's
   yaw-aware half-extents by its own clearance before the pairwise test,
   so interpenetration margins are explicit and tunable per object (a
   throne may demand 0.5 m of personal space; a crate 0). `collision:
   "none"` decor still never participates. Room-containment clamping
   stays UNPADDED: furniture flush against a wall (bookshelves) is wanted
   — walls remain exempt as causes vs their own mounts per §4.1.
2. **Wall-mount floor snap:** a wall-mounted object whose sill
   (`mount.height`) is within `WALL_MOUNT_FLOOR_SNAP = 0.25` m of the
   floor is a floor-reaching mount (doors, archways) whose LLM sill is a
   fumble — the builder snaps its bottom face to the wall's bottom edge
   (y = 0) with a logged warning. Real sills (windows at 0.8 m+) are far
   above the threshold and untouched. Prompt v5 keeps "doors: height
   exactly 0" as the soft guidance; the snap is the hard guarantee.

Prompt version bumps to `wb022-mount-5`.

## 5. Out of scope

Object-to-object anchors (WB-016); mounting lights; wall openings/cutouts
(walls stay solid — window glass remains an opaque beta primitive);
semantic repair rounds; multi-room surfaces.

## 6. Acceptance

- **A-1 (offline):** suite green — schema validator (anchor/relation
  pairing), grammar binding, builder math for all four walls + floor +
  ceiling (exact transform asserts), clamp warnings, wb008 fixture
  byte-compat back-compat.
- **A-2 (live):** UI-generated scene containing windows/doors builds with
  them embedded, parallel, and flush in the walkthrough harness
  (`~/scene_check`); clamped over-wide mounts visible in the log.
  Amendment A-2 additions: doors rest ON the floor (height 0), furniture
  stands on the floor plane, chairs sit beside (not inside) tables, and
  no solid object pokes through a wall - verified visually in the harness.
