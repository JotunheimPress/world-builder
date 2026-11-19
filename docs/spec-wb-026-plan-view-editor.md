# WB-026 — Scene Review Pipeline Phase 2: 2D Plan View Editor

**Status:** spec (approved 2026-11-18; implements
`docs/design-wb-026-plan-view-editor.md`, issue #10)
**Scope:** top-down XZ plan view with drag/rotate editing and resolver
feasibility hints. Godot round-trip, height editing, multi-room: out of
scope (design note).

## Decisions

- **D-1 — Server-resolved truth, folded into the review loop.** The plan
  renders from a `resolved` map computed server-side by importing
  `_placement_passes` from `godot_builder.build` — the SAME code the builder
  runs. No placement logic is duplicated in the browser, and the view can
  never drift from what builds. `POST /api/scene/review` and
  `POST /api/generate` both return the map.
- **D-2 — Drag semantics follow mount class.** Floor/unmounted drag writes
  `position.x/z`; wall-mounted objects drag along the wall tangent only and
  write `mount.offset_along`; ceiling-hanging drag writes `position.x/z`;
  rotate writes `rotation_deg.y` in 15° steps.
- **D-3 — Plain HTML5 canvas, zero dependencies.** Yaw-aware rectangles
  (true rotated corners), lights as circles, spawn marker, scale-to-fit.
- **D-4 — Single-file UI (revised after live test 2026-11-18).** The plan
  code was initially split into `appcode/wb_plan.py`; the archive contained
  the module, but pytincture's browser runtime does not resolve sibling
  imports (`appcode.wb_plan` / `wb_plan` both failed) — plan view never
  appeared. Reverted: `PlanView` is **inlined into `wb.py`** (which
  demonstrably loads). Any future `wb.py` module split needs pytincture-side
  import support verified first — do not assume sibling imports work.

## Requirements

### R-1 — `resolved` map in service responses
`POST /api/scene/review` and `POST /api/generate` return
`resolved: {<id>: {position: {x, y, z}, yaw, warnings: [...]}}` — computed
by running `_placement_passes` on the validated, catalog-applied scene.
Resolver failures degrade gracefully (empty map, UI falls back to manifest
transforms); they never fail the request.

### R-2 — Plan canvas render
Room outline from `room.size` (XZ, scale-to-fit with padding), each object
as a labeled rectangle using its resolved origin + yaw and its scale XZ
half-extents (true rotated corners), lights as colored circles at manifest
positions, PlayerSpawn as a distinct marker with facing arrow. Selected
object highlighted; ghost (in-flight drag) drawn dashed.

### R-3 — Drag/rotate editing (D-2 semantics)
Mouse drag on an object writes through to the manifest fields per mount
class; each drop triggers the review round trip so the plan re-renders from
fresh resolved truth. Rotate buttons (±15°) act on the selected object.
Provisional drag positions render as a dashed ghost until adopted.

### R-4 — Feasibility hints (non-blocking)
Objects whose `resolved.warnings` list is non-empty (the resolver would
push/clamp them) get a red outline in the plan — the user sees consequences
before building.

### R-5 — Selection sync
Click in the plan selects the same object as the table row and editor pane;
table selection highlights in the plan.

### R-6 — Tests
Service: review response's `resolved` equals a direct `_placement_passes`
call over the same scene (offline). All existing suites stay green.

## Acceptance

- **A-1:** fixture scene — the resolved map matches the emitted `.tscn`
  transforms (same pipeline, single source).
- **A-2:** live run — drag a table clear of a door in the plan view, send
  to builder, the built scene honors the new position.
