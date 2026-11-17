# WB-021 — Scene-check walkthrough harness + row-click hint

Status: approved (design discussed 2026-11-17) · Owner: Manticore side
Mirror: GitHub issue (type:requirement)

## 1. Purpose

Two usability gaps surfaced during live use of the WB-009 → WB-010
pipeline:

1. The object table's row-click → JSON detail-pane behavior is
   undiscoverable; users assume the detail pane is unrelated to the
   table.
2. There is no stable place to test built scenes in Godot. Built
   `.tscn` output lands in `data/scenes_outbox/<scene-id>/`, but
   assembling a Godot project around it is a manual multi-step chore
   repeated per scene.

## 2. Deliverables

### Part A — row-click hint (WB UI)

- Static hint line rendered just above the object table container:
  "Click on a row to see its JSON in the details pane below."
- Styling consistent with the existing muted helper text.
- No new UI framework usage (direct DOM, per appcode/wb.py patterns).

### Part B — `~/scene_check` walkthrough harness

- `~/scene_check/` initialized as a proper Godot project from
  `templates/godot_project/` (project.godot, main.tscn, main.gd, README).
- All existing outbox scene dirs copied into `~/scene_check/scenes/`.
  Copying the directory *is* the wiring: main.gd auto-discovers
  `scenes/<scene-id>/scene_001.tscn` (newest by scene-id).
- **Automatic sync:** the godot_builder watcher copies each newly built
  scene dir into the scene-check project right after a successful build.
  Idempotent: existing scene-id dirs are skipped (never overwritten).
  Destination from `SCENE_CHECK_DIR` env (default `~/scene_check`).
- **Scene selection:** `main.gd` honors `WB_SCENE=<scene-id>` env at
  launch to load a specific scene instead of the newest; unset keeps
  current behavior. Documented in the harness README.
- **CLI:** `python -m godot_builder sync` — one-shot backfill of all
  outbox scene dirs into the scene-check project (same idempotent rule).

## 3. Requirements

- R-1: Sync never modifies outbox content; it only copies out.
- R-2: Sync never overwrites an already-synced scene-id dir.
- R-3: `WB_SCENE` naming must match the emitted scene-id exactly;
  unknown ids fall back to newest with a console warning.
- R-4: Outbox dirs lacking `scene_001.tscn` are not synced.
- R-5: Harness stays out of version control (outside the repo); the
  template in `templates/godot_project/` remains the canonical source.

## 4. Acceptance

- A-1: offline unit tests — sync backfill (existing outbox), idempotent
  re-sync, missing-tscn skip; watcher post-build copy invoked on build.
- A-2: user walkthrough — `~/scene_check` opens in Godot, all current
  scenes present, newest loads with player rig, `WB_SCENE` override
  loads an older scene, next generated scene appears automatically.
