# WB-037 Design — Solver distribution invariants

**Status:** design note, 2026-12-04 — owner-directed ("spec out the
layout-solver distribution invariant so we don't lose track of it").
Split out of WB-036 by design: stacking is a deterministic solver defect,
not an LLM faithfulness issue an opinion can fix.

## Observed failure (The Wizard's Study, build study-20261204-223138)

Three braziers (catalog kind `torch`) rendered at a single point on the
north wall — and on top of the door. The built scene.json shows all three
at `mount wall_north, offset_along 0.0`, identical to the door's.

## Root cause (reproduced offline against `engine/solver.py`)

Two defects in the flank-honoring branch of the wall-fixture pass:

1. **The flank branch never registers its occupied span.** It checks the
   span is free against `occ`, then places the item — without appending
   the span. Every subsequent flank-eligible item sees the same free
   span and takes the same spot. Repro: door + window + sconce + mirror
   on wall_north, three separate count-1 `torch` items, one
   `flank torch→door` pair ⇒ all three torches at offset 1.2.
2. **The flank branch silently truncates count.** `offs = [flank]; n = 1`
   discards the remaining count units with no deferral and no warning
   (repro: one count-3 torch item + the same pair ⇒ one torch placed,
   two vanished, `needs_placement` empty, `warnings` empty).

Contributing factor upstream: the intent vocabulary has no `corner`
place, so "3 tall braziers in the corners" gets expressed as the nearest
available relation — a flank pair — which is exactly the code path with
these defects. Adding a `corner` place is a schema/grammar change,
recorded as a follow-on, not this spec.

## Design

**D-1 — Occupancy registration is unconditional.** Every wall placement
path (default span allocation, flank honoring, fireplace reservation,
door aprons) appends its occupied span to the wall's occupancy list in
the same step that places the object. No path may place without
registering.

**D-2 — Flank pairs place one unit; surplus spreads.** A flank pair
honors the intent for ONE unit of the paired kind; remaining count units
flow through the normal free-span allocation (they spread along the
wall) or, if nothing fits, defer with a warning per the existing
contract. Silent truncation is removed.

**D-3 — A post-solve distribution invariant is a safety net.** After the
solver places everything and before the scene is returned, a check pass
asserts per wall:

- no two wall-mounted objects' occupied spans overlap (min separation =
  half-width A + half-width B + TANGENT_GAP along the shared axis);
- no wall-mounted object's span overlaps a door's apron zone;
- every requested unit is either placed, deferred with a warning, or in
  `needs_placement` — none vanished.

On violation the solver first attempts a **fix-up re-allocation**
(violators re-allocate into free spans, deterministic order); if the
fix-up cannot satisfy the invariant, `solve_intent` raises `SolverError`
rather than returning a stacked scene. The invariant check is cheap
(O(n log n) per wall) and runs on every solve.

**D-4 — Determinism preserved.** Allocation order, tie-breaking, and
fix-up iteration are all deterministic (existing ordering rules; fix-up
re-allocates in id order into the same greedy free-span choice).

## Not covered

- `corner` place in the intent vocabulary (schema + grammar change;
  follow-on).
- Floor-furniture distribution quality (the empty-east-half problem from
  the Jolly Courtier run) — the floor grid spreads by construction but
  its quality tuning is a separate concern.
- Catalog coverage (stove/brazier kinds) — R-6 adjacent.
