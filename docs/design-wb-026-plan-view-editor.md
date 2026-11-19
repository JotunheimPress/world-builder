# WB-026 — Scene Review Pipeline, Phase 2: 2D Floor-Plan Editor

**Status:** implemented (2026-11-18) — see
`docs/spec-wb-026-plan-view-editor.md` and issue #10 for the completion
record. Depends on WB-025 (catalog + manifest editing), which landed first.
**Origin:** 2026-11-18 session discussion. The user wants graphical tools
to steer scenes toward intent; placement defects spotted visually
(door-through-table, window slivers, chairs inside tables) were all
top-down-plan visible before any Godot round-trip.

## Purpose

A top-down 2D plan view of the room in the WB UI, sitting between the WB-025
manifest stage and "Send to builder". Same JSON interchange, same schema
validation after every edit — this stage only adds a spatial view and
spatial editing of what Review 1 already manages.

## Deliverable — plan view in the WB UI

- Render: room outline from `room.size` (XZ), each object as a labeled
  rectangle (yaw-aware footprint) at its transform; lights as small circles;
  PlayerSpawn as a distinct marker
- Edit: drag-to-move (XZ), rotate (yaw steps), include/exclude — writing
  through to the same JSON fields Review 1 edits
- Feasibility hints (non-blocking, from the existing passes): red outline on
  objects the resolver would push/clamp, so users see consequences live
- Wall-mounted objects: drag along their wall's tangent only (the
  wall-tangent pass owns the same constraint)

## Why 2D, not 3D

Placement is an XZ problem (height comes from mount semantics); the browser
UI avoids a 3D engine dependency. True 3D review/editing belongs to Godot
itself — the endgame is a Godot-side export script (scene → JSON) so users
can adjust in the real editor and feed the pipeline backward. That round-trip
is a separate future ticket pairing with WB-011/WB-013; explicitly out of
scope here.

## Out of scope

Height editing in the plan view (Review 1 fields cover it), Godot
round-trip, live 3D preview, multi-room (beta rooms are single-room).

## Acceptance (draft)

- A-1: plan render matches emitted transforms for a fixture scene;
  drag/rotate writes valid schema JSON; resolver hints agree with
  `_placement_passes` warnings
- A-2: live run — user drags a table clear of a door in the plan view and
  the built scene honors the new position
