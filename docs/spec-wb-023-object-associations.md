# WB-023 — Object Associations: Parent/Child Placement Contract

Status: APPROVED (design agreed with Brian 2026-11-17)
Predecessor: WB-022 (surface mounting + clearance) — closed complete
Coordination: Brian's muninn-side **WB-016** ("superset schema") remains the
future home of the full association superset; this ticket ships the beta
subset additively. WB-016 must fold in `mount`, `clearance`, `parent_id`,
and `association` without breaking schema_version "1" scenes.

## 1. Purpose

WB-022 guarantees the **floor**: nothing may intersect a solid or violate its
clearance, and everything rests where its mount says. Live tavern testing
(A-2 re-verification, 2026-11-17) exposed the missing guarantee: *topology*.
The LLM placed "Chair 1A" 1.03 m and "Chair 1B" ~3 m from "Round Table 1" —
the resolver moved nothing because nothing overlapped. WB-023 lets the LLM
declare relationships and the builder enforce proximity, keeping the
limited local LLM's job declarative (D-1 of WB-022's philosophy).

## 2. Deliverables

1. Schema: optional `parent_id`, `association`, `max_distance` on
   `SceneObject` + cross-object validation (refs, pairing, bounds).
2. Grammar: the three optional fields on both `sceneObject` alternatives
   (hand-written, per directive; binding test extended).
3. Builder: `_enforce_associations` pass after `_resolve_overlaps` —
   distance-cap enforcement with per-type defaults, wall-mount exemption,
   logged corrections.
4. Prompt v4: association vocabulary + per-type defaults documented.
5. Tests: validation cases, enforcement cases, back-compat golden guard.

## 3. Requirements

- **R-1 (ref integrity):** `parent_id` must reference an object **earlier
  in the same room's objects list**. Dangling or forward refs are a schema
  validation failure (repair-round trigger). Cycles are impossible by
  construction (single forward-only edge, no multi-parent).
- **R-2 (pairing):** `association` is required iff `parent_id` is set, and
  forbidden otherwise. `max_distance` requires `parent_id` (bounds: 0.5–20 m).
- **R-3 (enforcement):** for every child with a parent, if the distance
  between child and parent origins exceeds the effective cap, the child is
  moved back to the cap boundary along the parent→child direction (XZ for
  floor-standing objects) and a warning is logged with both ids and the
  correction distance. The builder never moves the parent.
- **R-4 (exemptions):** wall/ceiling-mounted objects (either `mount` present)
  are exempt — their position is derived authoritatively from room geometry
  (WB-022 §4). Objects with `collision: "none"` (rugs) are still
  distance-capped: association is topology, not collision.
- **R-5 (per-type defaults):** builder-side table, overridable per-object:
  `furniture_set: 1.5 m`, `decor_group: 2.5 m`. Explicit `max_distance`
  on the child wins over the type default.
- **R-6 (additivity):** absent the new fields, emitted output is
  byte-identical to the pre-WB-023 builder (existing golden baseline test
  extended to cover the new pass being a no-op).
- **R-7 (clarity):** every correction is logged (`association pull-back:
  <child> -> <parent> moved <d>.2f m`), so prompt tuning can see what the
  LLM got wrong.

## 4. Decisions (closed)

- **D-1 — declared, not inferred:** the builder never guesses
  relationships. An unassociated lamp inside a table is handled by the
  WB-022 resolver, not associations.
- **D-2 — cap lives on the association, not a parent flag:** per-type
  defaults (R-5) + optional explicit override. Avoids every parent carrying
  a redundant buffer flag; `clearance` (WB-022) already covers the
  "nothing inside me" guarantee for solids.
- **D-3 — placement contract, not scene-graph:** children stay flat nodes
  in the emitted tree. Association is a placement guarantee only; Godot
  re-parenting (for WB-011 Meshy replacement) is noted there as future work.
- **D-4 — XZ distance for floor objects:** chair/table caps measure planar
  spread; height differences are the mount system's job.

## 5. Out of scope

- Multi-parent, sibling-spacing semantics, ordered furniture sets.
- Scene-graph re-parenting (WB-011 follow-up).
- LLM-chosen cap values beyond the 0.5–20 m sanity band (R-2).
- Brian's WB-016 superset semantics (anchors to objects, relationship
  taxonomy beyond the two beta types).

## 6. Acceptance

- **A-1:** offline suite green — R-1/R-2 validation rejections, R-3 cap
  enforcement (pull-back math asserted), R-4 exemptions, R-6 byte-identical
  unmounted output, binding test covers the three new keys/enums.
- **A-2:** live regenerate of a tavern with table + associated chairs;
  Brian's visual pass confirms chairs sit near their tables and the
  builder log shows any pull-backs.

## Amendment 3 — Placement feasibility zones (2026-11-18)

**Origin:** live verification of `fantasy-tavern-common-room-20261117-230545`
(complex-scene stress test) plus design discussion. Five confirmed defects:
mounted-vs-mounted overlap unhandled, sconce lights emitted outside the room
shell, unparented hearth/fire assembly, chandelier rod drop double-count,
chairs squeezed into tables by the room-boundary clamp.

### R-A1. Association zones (child placement by constrained sampling)

Children of an association (`parent_id`) are placed by **feasibility
sampling**, replacing push-out as the primary mechanism:

- **Candidate set:** 24 angles around the parent (`ANGLE_SAMPLES = 24`),
  radial band from parent clearance (buffer) out to the association's
  `max_distance` — the "donut."
- **Feasibility checks per candidate:** (a) fully inside the room's inner
  shell, (b) no overlap with any solid object + its clearance, (c) no overlap
  with the parent, (d) does not cover the PlayerSpawn footprint.
- **Selection:** first feasible candidate nearest to the LLM's original
  position (deterministic; intent-preserving).
- **Escalation:** if no candidate is feasible, widen the outer radius by
  +0.5 m and resample (max 2 escalations); if still none, fall back to the
  existing minimal-translation push-out with a logged warning. Never reject,
  never emit an illegal placement silently.
- **Ordering:** children claim spots in list order before the generic overlap
  pass runs; claimed spots are excluded from later candidates' feasibility
  checks. The generic resolver still runs afterward for *unparented* objects.

### R-A2. Wall-tangent zones (mounted-vs-mounted separation)

Wall-mounted objects are children of the wall surface under the same
mechanism, substituting the radial donut with a 1-D band along the wall's
tangent axis (`offset_along ± object half-width`):

- Candidates sampled along the tangent; feasibility = no overlap with other
  objects mounted on the same wall, inside the wall's tangent span,
  bottom-face snap preserved (amendment-2 rule), floor not intersected for
  wall-mounted slots.
- Selection nearest the declared `offset_along`; same escalation + push-out
  fallback. Applies per-wall independently; objects on different walls never
  interact.

### R-A3. Light containment and light mounts

- **Lights gain optional `mount` and `parent_id`** (schema + grammar +
  binding tests). `Light.mount` uses `MountSpec` with the same
  anchor/relation pairing rules (walls→adjacent for sconces, ceiling→hanging
  for chandeliers); position/rotation derived by the same §4 math as objects,
  then offset outward/0.3 m into the room so the emitter sits in open air,
  not inside the fixture mesh.
- **Lights without mount/parent are clamped** into the room's inner shell
  (lights may overlap objects; they are non-physical). No light may be
  emitted outside the room bounds — the 230545 outside-the-wall sconce
  lights become impossible by construction.

### R-A4. PlayerSpawn clearance

- After all object passes: if the spawn point intersects any solid +
  clearance (capsule footprint, `SPAWN_CLEARANCE_RADIUS = 0.4 m`, 0.25 m
  rings, 8 directions, max 4 m), relocate to the nearest legal point,
  preserve `facing_deg`, log the relocation. Spawn placement also
  participates in R-A1 check (d) as an exclusion.

### R-A5. Prompt v6 and UI default

- Prompt v6 (`wb023-assoc-3`) additions: fireplace hearth/fire/logs **must**
  be `parent_id` children of the fireplace; hanging rods/chains use
  `mount.height: 0` with length in `scale.y` (never both); explicit
  opposite-wall instruction honored as stated; aspect-ratio reminder
  ("twice as long as wide" ⇒ `size.x ≈ 2 × size.z`); wall-slot spacing
  guidance (≥0.5 m between wall-mounted fixtures).
- **WB UI default prompt** in `appcode/wb.py` changes to the complex tavern
  scenario (common room, tables+chairs per table, stone fireplace, opposite
  main door, kitchen door on short wall, flanking windows, flanking sconces,
  ceiling chandelier) as the standing stress-test prefill.

### Acceptance (Amendment 3)

- **A-1:** offline tests — donut sampling (table near wall ⇒ chair rotated
  into free space, never inside table), wall-tangent separation (fireplace/
  door same-slot ⇒ separated), escalation fallback, light containment clamp,
  light mount derivation, spawn relocation, binding tests for the light
  schema additions; full suites green; wb008 fixture golden output unchanged.
- **A-2:** live walkthrough of a regenerated complex-tavern scene: no chair
  inside any table, fireplace and main door on opposite walls, sconce lights
  at their sconces inside the room, chandelier above head height, spawn
  standing in open floor.

### Out of scope

Object-to-object anchoring beyond parent/child distance (free-form "attach
to that shelf" geometry), navmesh generation, non-convex clearance shapes.

### Open discussion — grammar surface management

Explicit follow-up (Brian's and Manticore's sides to discuss): every
amendment so far has grown the grammar surface (mount, clearance, now light
mount/parent_id — three optional groups per `sceneObject`/`light`
alternative). With a ~9B local model, generated-token budget and constraint-
satisfaction accuracy both degrade as the surface grows. Ideas to evaluate
in a dedicated ticket: schema-version-gated grammar variants (v1 lean vs v2
full), folded/compact encodings (arrays over verbose objects), or generating
*placement programs* instead of raw transforms. No runtime generation — any
variant stays a hand-written static artifact per the grammar directive.
