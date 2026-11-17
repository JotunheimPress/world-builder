# World Builder Scene Viewer — Godot 4.7 project template

Minimal Godot 4 project for viewing scenes built by `godot_builder`
(WB-010). Pinned to **Godot 4.7.2** (host version, decision D-1);
phase 1 scenes are format-3 `.tscn` text, stable across Godot 4.x.

## Layout

| File | Purpose |
|---|---|
| `project.godot` | Project config; main scene = `main.tscn`; input map (D-5); `[xr]` OpenXR stub disabled |
| `main.tscn` | Root scene (format 3, script wired) |
| `main.gd` | Auto-loads the newest `scenes/<scene-id>/scene_001.tscn`, wires the player rig (D-3) |
| `player.tscn` | WB-020 desktop rig: `CharacterBody3D` → `XROrigin3D` → `Camera3D` + capsule collider |
| `player.gd` | WASD/mouse-look/gravity movement (D-2), Esc mouse-capture toggle |
| `scenes/` | Drop-in directory for built scene directories (see `scenes/README.md`) |

## Usage

1. Build a scene: `python -m godot_builder build <scene.json>` (or drop
   JSON into `data/scenes_inbox/` and run `python -m godot_builder watch`).
2. Copy the resulting `<scene-id>/` directory from `data/scenes_outbox/`
   into this template's `scenes/` folder.
3. Open this folder in Godot 4.7.2 and press **F5**. The root scene finds
   the newest scene id by name (UTC-timestamped, so newest = greatest
   name) and instantiates it — no rewiring needed.

## Controls (WB-020 desktop rig)

- **WASD** — move (relative to view yaw)
- **Mouse** — look (captured on start)
- **Esc** — release/re-capture the mouse
- Gravity on; **no jump/sprint** by design (spec out-of-scope)

The rig spawns at the scene's `PlayerSpawn` marker (position + facing
yaw) and the emitted preview `Camera3D` is deactivated automatically
(D-3). The rig's `XROrigin3D` is the future VR anchor — WB-013 drops an
`XRCamera3D` under it and flips `xr/openxr/enabled`; nothing above it
changes.

## What the builder guarantees (R-8 globals)

Built scenes carry their own viewability baseline: `PlayerSpawn` Marker3D,
preview `Camera3D` at spawn (+1.6 m eye height, spawn yaw), `WorldEnvironment`
with procedural sky (ambient 0.3), and a dim `wb_fill_light` DirectionalLight3D
(0.2) — so every scene renders navigably even if the LLM lights are weak.

## Deferred by design (later WBs)

Per the WB-010/WB-020 decisions, this template intentionally does **not** include:

- VR locomotion / controller anchors, interaction, teleport (WB-013+)
- jump/sprint/crouch, audio listeners
- navmesh baking (Godot-runtime work)
- Meshy model loading (WB-011) — built scenes carry `wb_meshy_prompt`
  metadata placeholders for it to consume (flat slash-free identifier —
  Godot 4.7 rejects `/` in metadata names; see spec amendment)

VR: `project.godot` ships the `[xr]` OpenXR section **disabled**; WB-013
flips it and swaps the preview camera for `XROrigin3D`.

## WB-021 — scene-check harness + runtime picker

- `main.gd` orders scenes **by build time (mtime)**, never lexicographic
  (R-6) — the newest built scene loads on boot.
- **Runtime scene picker (R-7):** in the running game, **Tab** /
  **Shift+Tab** cycle scenes (wrap-around); the overlay shows the
  current scene id and the rig re-spawns at each scene's `PlayerSpawn`.
- The player rig lives in `main.tscn` (the shell), **not** in generated
  scenes — running a bare `scene_001.tscn` with F6 shows only the
  static preview camera and is not walkable, by design.
- `python -m godot_builder sync` backfills `~/scene_check` (or
  `SCENE_CHECK_DIR`) from the outbox; the watcher syncs after every build.
