# WB-037 Spec — Solver distribution invariants

Design: `design-wb-037-solver-distribution-invariants.md`. Target:
`engine/solver.py` wall-fixture pass + a post-solve invariant check.

## R-1 — Unconditional occupancy registration

- **R-1.1** — Every code path that places a wall-mounted object (default
  free-span allocation, flank honoring, fireplace reservation, doors)
  appends the placed object's occupied span
  `(off - width/2 - gap, off + width/2 + gap)` to that wall's occupancy
  list in the same step.
- **R-1.2** — Specifically, the flank branch (the WB-034 honoring path)
  registers its span; the repro (door + window + sconce + mirror + three
  separate count-1 torch items + a `flank torch→door` pair) must yield
  three DISTINCT offsets after this spec.

## R-2 — Flank pairs place one unit; surplus spreads

- **R-2.1** — A flank pair fixes the position of exactly ONE unit of the
  paired kind; `count - 1` remaining units continue through the normal
  free-span allocation on the same wall.
- **R-2.2** — Units that cannot fit defer with a warning (existing
  `_defer` contract) and appear in `needs_placement` — the repro case
  "count-3 torch + flank pair" must place 1 flanking + 2 spread (or defer
  with warnings), never silently vanish.

## R-3 — Post-solve invariant check

- **R-3.1** — Before `solve_intent` returns, a check pass asserts, per
  wall: no two wall-mounted spans overlap; no wall span intersects a door
  apron zone; placed + deferred + needs_placement counts equal requested
  counts for every item.
- **R-3.2** — On violation, a deterministic fix-up re-allocates violators
  into free spans (id order, existing greedy largest-span choice) and
  re-runs the check.
- **R-3.3** — If the fix-up cannot satisfy the invariant, `solve_intent`
  raises `SolverError` — a stacked scene must never reach the pane,
  builder, or user.
- **R-3.4** — The check is pure (no I/O, no randomness) and O(n log n)
  per wall.

## R-4 — Determinism

- **R-4.1** — Same intent + same catalog ⇒ byte-identical scene
  (existing property; fix-up must not introduce ordering ambiguity).

## R-5 — Tests

- **R-5.1** — Regression: the exact Wizard's Study repro (three separate
  count-1 wall items of one kind + a flank pair on the same wall as a
  door) spreads to distinct offsets.
- **R-5.2** — Regression: count-3 + flank pair places 1 flanking and
defer / spreads the remainder with warnings — none vanish.
- **R-5.3** — Unit tests for the invariant check: an overlapping fixture
  set triggers fix-up; an unsatisfiable set raises SolverError.
- **R-5.4** — Existing WB-034 tests (opposite-wall rule, apron slides,
  span allocation) stay green.

## Acceptance

A-1: all R-5 tests pass offline. A-2 (live): the next corner-brazier-like
prompt renders braziers in three distinct locations; the drawio PNG shows
no co-located distinct-id objects.

## Out of scope

`corner` place in the intent vocabulary (schema/grammar follow-on),
floor-furniture distribution tuning, catalog stove/brazier kinds.
