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
