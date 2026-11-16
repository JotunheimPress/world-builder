# WB-020 — Desktop-First Player Rig + Room-Shell Collision

**Status:** approved (this document is the spec of record; mirrored to GitHub
Issues as `type:requirement`)
**Depends on:** WB-010 (godot_builder + template, closed), WB-008 (schema v1)
**Design note:** the discussion that produced this spec is preserved in this
file itself (decisions D-1..D-5) — reviewed and approved 2026-11-16.

## 1. Purpose

WB-010 emits a **static preview** scene: a Camera3D at the spawn point and no
player-controlled movement. Walking through a built scene today requires the
editor's god-mode fly camera. WB-020 adds a **desktop-first player rig** to
the template project so scenes are walkable with mouse/keyboard immediately,
while keeping the node hierarchy XR-ready: when VR integration arrives, the
only change is enabling OpenXR and swapping the inner camera — the rig,
movement, and collision design stay untouched.

Walking is only possible if the scene has walkable collision, which WB-010
deliberately deferred. WB-020 therefore also amends the builder to emit
**room-shell collision** (floor + walls) — the gap logged on issue #2 during
the WB-010 A-2 walkthrough.

## 2. Deliverables

1. **Builder change (`godot_builder/build.py`)** — emit room-shell collision
   per **R-9** below (floor + 4 walls as `StaticBody3D` + `BoxShape3D`).
2. **Template rig (`templates/godot_project/player.tscn` + `player.gd`)** —
   the dual-mode rig per **D-1**, with movement per **D-2** and input actions
   per **D-5**.
3. **Template wiring (`main.gd`)** — spawn the rig at the scene's
   `PlayerSpawn` marker and deactivate the emitted preview camera per **D-3**.
4. **Project config (`project.godot`)** — input map (**D-5**); Godot default
   gravity (9.8) is kept; `[xr]` OpenXR stays **disabled**.
5. **Spec amendment (WB-010 doc)** — add R-9 to the requirements list with a
   dated amendment note.
6. **Tests** — offline suite extension for R-9 (A-1) plus structural checks
   of the rig wiring.

## 3. Requirements

- **R-1 (R-9 in WB-010 numbering):** the builder emits collision for the
  room shell — a `StaticBody3D` named `FloorCollision` parented to the room
  node with a `BoxShape3D` (size.x × 0.1 × size.z slab, top face flush with
  y = 0), and one `WallCollision` static body per wall with a `BoxShape3D`
  matching each wall mesh. No schema changes; collision presence is a
  builder constant, not a scene-JSON field.
- **R-2:** the rig hierarchy is `CharacterBody3D` → `XROrigin3D` → `Camera3D`
  (eye at +1.6 m local). `XROrigin3D` is inert while OpenXR is disabled and
  becomes the tracking origin when it is enabled later — no re-architecture.
- **R-3:** movement is WASD relative to camera yaw on the XZ plane; mouse
  capture on start (Esc releases); gravity applies at Godot's default; no
  jump/sprint/crouch in beta.
- **R-4:** the rig is placed at the scene's `PlayerSpawn` marker position
  with yaw from the marker (preserving the `-facing_deg` convention); the
  scene's emitted preview `Camera3D` is deactivated (`current = false` /
  hidden) when the rig is active. If no marker exists, the rig spawns at the
  origin. Builder output files are **not** modified at runtime — placement
  is done on instantiated nodes only.
- **R-5:** all input is bound through named actions in `project.godot`
  (`move_forward`, `move_back`, `move_left`, `move_right`,
  `toggle_mouse_capture`) — no raw keycodes in scripts.
- **R-6:** all existing WB-010 behavior is preserved: emitted scene text is
  additive (new shell-collision nodes only), scene-id/outbox layout, R-1
  no-output-on-invalid, and the 28 existing tests still pass.

## 4. Decisions (closed)

- **D-1:** rig hierarchy `CharacterBody3D` → `XROrigin3D` → `Camera3D` (above).
- **D-2:** movement set WASD + mouse-look + gravity; no jump/sprint/crouch.
- **D-3:** rig teleports to `PlayerSpawn`; preview camera deactivated at
  runtime; builder output unchanged.
- **D-4:** shell collision via `BoxShape3D` slabs (floor 0.1 m thick, walls
  matching the WB-010 wall meshes) — simple, robust, sufficient for rooms.
- **D-5:** named input actions in `project.godot`.

## 5. Out of scope

Jump/sprint/crouch, VR controller anchors and XR hand tracking, OpenXR
enabling itself, navmesh baking, teleport/locomotion variants, interaction
raycasts, audio listener tuning, multiplayer/networking.

## 6. Acceptance

- **A-1:** offline test suite green, including new R-9 shell-collision
  assertions (floor + 4 wall bodies with correct sizes/positions) and rig
  wiring checks; all 28 WB-010 tests still passing.
- **A-2:** visual walkthrough in Godot 4.7.2 — rig spawns at the marker with
  correct facing; WASD + mouse-look navigates the study; the floor holds
  (no falling through); each wall blocks (no clipping out of the room);
  Esc releases the mouse; the emitted preview camera is not the active view.
