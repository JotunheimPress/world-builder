# World Builder Scene Viewer — Godot 4.7 project template

Minimal Godot 4 project for viewing scenes built by `godot_builder`
(WB-010). Pinned to **Godot 4.7.2** (host version, decision D-1);
phase 1 scenes are format-3 `.tscn` text, stable across Godot 4.x.

## Layout

| File | Purpose |
|---|---|
| `project.godot` | Project config; main scene = `main.tscn`; `[xr]` OpenXR stub disabled |
| `main.tscn` | Root scene (format 3, script wired) |
| `main.gd` | Auto-loads the newest `scenes/<scene-id>/scene_001.tscn` at startup |
| `scenes/` | Drop-in directory for built scene directories (see `scenes/README.md`) |

## Usage

1. Build a scene: `python -m godot_builder build <scene.json>` (or drop
   JSON into `data/scenes_inbox/` and run `python -m godot_builder watch`).
2. Copy the resulting `<scene-id>/` directory from `data/scenes_outbox/`
   into this template's `scenes/` folder.
3. Open this folder in Godot 4.7.2 and press **F5**. The root scene finds
   the newest scene id by name (UTC-timestamped, so newest = greatest
   name) and instantiates it — no rewiring needed.

## What the builder guarantees (R-8 globals)

Built scenes carry their own viewability baseline: `PlayerSpawn` Marker3D,
preview `Camera3D` at spawn (+1.6 m eye height, spawn yaw), `WorldEnvironment`
with procedural sky (ambient 0.3), and a dim `wb_fill_light` DirectionalLight3D
(0.2) — so every scene renders navigably even if the LLM lights are weak.

## Deferred by design (phase 2 / later WBs)

Per the WB-010 decisions, this template intentionally does **not** include:

- player movement controller (CharacterBody3D stub was proposed as a follow-on)
- physics/gravity defaults, audio listeners
- navmesh baking (Godot-runtime work, phase 2)
- Meshy model loading (WB-011) — built scenes carry `wb_meshy_prompt`
  metadata placeholders for it to consume (flat slash-free identifier —
  Godot 4.7 rejects `/` in metadata names; see spec amendment)

VR: `project.godot` ships the `[xr]` OpenXR section **disabled**; WB-013
flips it and swaps the preview camera for `XROrigin3D`.
