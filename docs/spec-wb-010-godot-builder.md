# WB-010 Spec — Host-side Godot Builder & Project Template

**Status:** DRAFT — awaiting review
**Task:** WB-010 (P1). Depends on WB-004 (schema), WB-009 (working scenes).
Blocks WB-011 (Meshy).
**Design source:** `world-builder-architecture.md` §4.3–4.4, §5.1.

## 1. Purpose

Turn a validated beta scene JSON (schema v1) into Godot-viewable scene files.
Beta scope is **`.tscn` text scenes only** — `.scn`/`.pack` are phase 2 (§8).

## 2. Deliverables

| Path | What |
|---|---|
| `godot_builder/build.py` | JSON → `.tscn` emitter (pure Python, no Godot binary) |
| `godot_builder/watch.py` | Inbox watcher: poll `SCENE_INBOX`, build, move JSON to done/ |
| `godot_builder/__main__.py` | CLI: `python -m godot_builder build <file>` / `watch` |
| `godot_builder/emit_tscn.py` | .tscn text-format primitives (sub_resources, nodes, transforms) |
| `templates/godot_project/` | Minimal Godot 4 project: `project.godot`, root scene wiring, VR-ready stub |
| `tests/test_godot_builder.py` | Offline unit tests + fixture build |

## 3. Environment contract

- `SCENE_INBOX` (default `data/scenes_inbox/`) — builder input JSON drops.
- `SCENE_OUTBOX` (default `data/scenes_outbox/`) — per-scene directories written here.
- Output layout per architecture §4.4: `<scene-id>/scene_001.tscn` plus the
  consumed JSON copied alongside for provenance.
- Scene id = `<name-slug>-<UTC yyyymmdd-hhmmss>` (beta JSON has no id field; the
  builder assigns one deterministically from name + arrival time).
- No Godot binary required for phase 1 (text emission only).

## 4. Mapping rules (schema v1 → Godot 4 node tree)

Root `Node3D` named from `scene.name`; `description` stored as root metadata.
Per room: child `Node3D` (room `id`), floor `MeshInstance3D` (`PlaneMesh`,
`size.x × size.z`) + four wall `MeshInstance3D` (`BoxMesh`, thin along the
touched axis, height `size.y`). Builder-neutral materials: floor/wall get
distinct flat `StandardMaterial3D` colors (constants, not schema fields).

Each `scene_object` → `StaticBody3D` (unless `collision == "none"`: plain
`MeshInstance3D`) with `MeshInstance3D` + `CollisionShape3D` children:
- `kind=primitive` → mesh class = `primitive` value verbatim (grammar enums
  are Godot 4.4 class names by design). Mesh size = object `scale` applied to
  the unit mesh via node transform; collision shape chosen by `collision`
  field: `box→BoxShape3D`, `cylinder→CylinderShape3D`, `sphere→SphereShape3D`,
  `mesh→ConcavePolygonShape3D` placeholder box in phase 1 (trimesh needs a
  real mesh; deferred), `none→` no body.
- `kind=custom_model` → placeholder `BoxMesh` (see D-2), `meshy_prompt` stored
  in node metadata `wb/meshy_prompt` for WB-011 to consume.
- Transform: position is meters Y-up; `rotation_deg` → radians; basis =
  rotation × scale (12-float Godot transform). Rotation applied about Y
  primarily; x/z as given.

Each `light` → `OmniLight3D`/`SpotLight3D`/`DirectionalLight3D`, `light_energy`,
`Color(#rrggbb)`. Spot direction: beta points spots at room center (schema has
no direction field — B-3 candidate).

`player_spawn` → `Marker3D` named `PlayerSpawn`, yaw from `facing_deg`.
`navmesh_hint` → root metadata `wb_navmesh_hint` (baking is Godot-runtime
work, phase 2).

__Spec amendment (WB-010 Step 4, verified against Godot 4.7.2 headless):__
metadata identifiers must be **flat, slash-free** names — Godot 4.7's
`Object::set_meta` rejects identifiers containing `/`
(`Invalid metadata identifier`), which silently drops the value on scene
load. The spec's original `wb/meshy_prompt` / `wb/navmesh_hint` /
`wb/builder_generated` spellings are therefore renamed to
`wb_meshy_prompt` / `wb_navmesh_hint` / `wb_builder_generated`. Same
namespace intent (WB-011 handoff unchanged), valid engine identifiers.

## 5. Requirements (numbered, testable)

- **R-1** `build.py` consumes any schema-v1 JSON that passes `models/schema.py`
  validation and emits one `.tscn`; malformed JSON → non-zero exit + message,
  no output file.
- **R-2** Emitted `.tscn` uses Godot 4 text-scene format 3, `load_steps` and
  node counts consistent with the scene contents; parseable by Godot 4.x.
- **R-3** Every object/light/spawn in the JSON appears in the emitted tree with
  matching transform values (positions exact, rotations to 0.01 rad).
- **R-4** Collision mapping per §4; `collision="none"` objects carry no body.
- **R-5** `custom_model` objects emit placeholders carrying `wb/meshy_prompt`.
- **R-6** `watch.py` processes every JSON appearing in `SCENE_INBOX`
  (2 s poll), moves it to `<scene-id>/scene.json` on success, to
  `data/scenes_failed/` on validation error, and never crashes on a bad file.
- **R-7** Unit tests (offline, no Godot, no LLM): fixture tavern JSON → build →
  structural assertions (R-2/R-3/R-4/R-5) on the emitted text.

## 6. Acceptance

- **A-1** `tests/test_godot_builder.py` green offline.
- **A-2** The live tavern scene (from WB-009 run) built via `watch`, opened in
  the host Godot editor, shows the room shell, 24 objects, 7 lights at the
  documented positions (user visual check).

## 7. Out of scope (phase 2 / later WBs)

`.scn` + `.pack` export (needs a Godot binary + export templates), navmesh
baking, Meshy model loading (WB-011), multi-room scenes (WB-016), material
quality work.

## 8. Decisions needed

- **D-1 Godot binary / version pin.** Doc pins 4.4-stable; host has 4.7.2
  (Flatpak). Phase 1 (.tscn) is format-3 text, stable across 4.x — no binary
  needed. For phase 2 (`.scn`/`.pack`) we must either install a native 4.4
  binary or re-pin the doc to 4.7. Decision deferred to phase 2 start; phase 1
  is unaffected.
- **D-2 custom_model placeholder.** Proposal: 1 m `BoxMesh`, distinct
  semi-transparent material, node name = object name, so scenes are visually
  identifiable and WB-011 swaps meshes in place. Alternative: skip emitting
  these objects until WB-011 (rejected: hides objects from review).
- **D-3 Spot-light direction.** Proposal: beta aims spots at room center;
  schema direction field is a WB-016 superset item (already noted in #37).

I agree with the Deliverables, Mapping Rules, and Numbered Requirements.
- D-1: Since I have 4.7.2 installed, let's go with that one though it doesn't sound like it is going to make a difference for Phase 1.
- D-2 Keep the custom model placeholder as suggested.
- D-3: I agree with your proposal for spots aimed at room center.

Before we move to implementation, what about room globals like light and cameras? I believe we need to explicitly define those at some point for the scene to be viewable in the Godot player.

Good catch — without those, the built scene would open in the editor but render black or disorienting in the player. Here's my proposal for the globals, designed so the beta schema stays untouched (these are __builder-emitted constants__, not new JSON fields — WB-016's superset can formalize them later if we ever want LLM control over atmosphere):

## Proposed globals the builder emits (new requirement R-8)

__1. `Camera3D` — preview camera at the spawn point__

- Positioned at `player_spawn.position` + __1.6 m eye height__, yaw from `facing_deg` (Godot camera convention: `-Z` forward, so rotation math is `yaw = -facing_deg` converted to radians)
- This makes the scene immediately viewable in the player from the player's perspective — and it's the same anchor the VR runtime will use later (`XROrigin3D` replaces the camera at WB-013 integration; for desktop beta, the Camera3D *is* the viewer)
- Optional second "overview" camera isn't worth it for beta — the editor's free camera covers review needs

__2. `WorldEnvironment` — baseline atmosphere__

- `Environment` with a `ProceduralSkyMaterial` (simple blue-sky/ground gradient — tavern windows looking onto "lightly forested area" will actually show sky, not void)
- __Ambient light__ at a modest constant (e.g. energy 0.3, source: sky) so geometry is never pitch-black even if the LLM under-lights a scene
- No tonemapping/glow fanciness in beta — defaults only

__3. `DirectionalLight3D` — fill light (constant, dim)__
- A low-energy (e.g. 0.2), slightly angled fill so *every* scene is minimally navigable regardless of what the LLM generated — your 7-light tavern would look fine without it, but a scene with one weak omni light wouldn't
- Named `wb_fill_light` with metadata marking it builder-generated, so it's easy to identify/toggle later

## Design rationale

All three are __builder constants in one dict at the top of `build.py`__ — single place to tune, zero schema changes, zero grammar changes. That's the right beta boundary: the LLM controls *content*, the builder guarantees *viewability*. If we later want scenes to carry their own environment settings (time of day, fog), that's a WB-016 superset `environment` section — I'll note it on #37 alongside the spot-direction item.

__Spec amendment:__ add §4.4 "Globals" with the three items above, renumber the requirement to R-8, and extend A-2's acceptance checklist with "camera at spawn, sky visible through window openings, scene navigable even with LLM lights disabled" (that last one is testable by toggling the fill light in-editor).

Does this cover what you had in mind — or were you also thinking about things like audio listeners, gravity/physics defaults, or player movement controllers (those would be *template* concerns in `templates/godot_project/` rather than builder output, and I'd propose a minimal CharacterBody3D controller stub in the template as a follow-on question)?

That covers the basics of what we will need - things like audio listeners, gravity/physics defaults, and player movement controls can all be enhancements later.

Handoff state verified — everything you need survives the session change. Here's the complete picture for starting fresh:

## Verified handoff state

__Files & git (both repos clean and in sync with origin):__

- `world-builder/docs/spec-wb-010-godot-builder.md` — __143 lines, contains your R-8/globals amendments__ (your copy-paste landed; 2 R-8 references confirmed). It's __untracked/uncommitted__ — that's intentional, since the spec hasn't been formally approved-and-mirrored yet
- `world-builder` HEAD: `1d40bd7` (WB-009 Step B, pushed)
- `jp-parent` HEAD: `4709630` (task file + pointer, pushed)

__Live services still running (no restart needed):__

- KoboldCPP on `:5001` — serving the pinned Qwen model, healthy
- WB UI dev server on `:5015` (PID 288554) — health reports `kobold_ok: true`; the browser UI with the working Generate button is live at `http://127.0.0.1:5015/`

## Where we left off (WB-010, for the new session's first prompt)

All decisions are closed and recorded inside the spec file itself:

- Deliverables / Mapping Rules / R-1…R-7 + A-1/A-2 — approved
- __D-1:__ Godot __4.7.2__ (your host's version; no Phase-1 impact)
- __D-2:__ custom_model → 1 m placeholder box with `wb/meshy_prompt` metadata (WB-011 handoff)
- __D-3:__ spot lights aimed at room center
- __R-8 (new):__ builder-emitted globals — Camera3D at spawn (+1.6 m eye height, `-facing_deg` yaw), WorldEnvironment with procedural sky + ambient 0.3, dim `wb_fill_light` directional (0.2) — all builder constants, no schema changes; audio/physics/player-controller deferred as enhancements
- A-2 extended: camera at spawn, sky visible through windows, navigable with LLM lights disabled

__The new session's work queue, in order:__

1. Read `world-builder/docs/spec-wb-010-godot-builder.md` first (as you planned)
2. Commit the approved spec, mirror it as a `type:requirement` issue for Brian
3. Implement: `godot_builder/build.py` + `emit_tscn.py` + offline fixture test (no Godot binary needed) → then `watch.py` inbox flow → then __A-2: build your tavern scene and open it in Godot 4.7.2__ for the visual check

__Suggested opener for the new session:__ *"Start by reading `world-builder/docs/spec-wb-010-godot-builder.md` — the WB-010 spec with all decisions approved. Commit it, mirror to an issue, and begin implementation per the dev cycle."*

That's everything — the durable artifacts (spec, task files, cheatsheet, gotchas log, Issues) carry all the state, so nothing depends on this conversation's memory. Good session; see you in the next one.

---

## Amendment — 2026-11-16 (A-2 visual-check findings)

1. **Metadata identifiers must be slash-free.** Godot 4.7 rejects `/` in
   metadata identifiers at load time (`set_meta` error), so the emitted
   names are the flat `wb_meshy_prompt` / `wb_navmesh_hint` /
   `wb_builder_generated` (fix: commit `ef8fffd`, spec §4 updated).
2. **Scale is baked, not transformed.** Object `scale` is baked into
   mesh/shape sizes (D-2 placeholder boxes included, so placeholders keep
   the intended footprint) and node transforms are rotation-only — Godot
   warns on non-uniform-scaled `StaticBody3D` and physics is unreliable in
   that case.
3. **D-3 aim point corrected.** Rooms are centered on the origin (walls at
   ±size/2), so spots aim at the true room center `(0, size.y/2, 0)`, not
   the `(size.x/2, size.y/2, size.z/2)` corner the first implementation
   targeted (caught by A-2: both sconce spots visibly aimed wrong).
4. **R-9 added (WB-020, 2026-11-16):** room-shell collision — the builder
   emits a `FloorCollision` StaticBody3D (BoxShape3D slab size.x × 0.1 ×
   size.z, top face flush with y = 0) and one static body per wall
   (`WallNCollision` etc., BoxShape3D matching each wall mesh). Builder
   constants, not schema fields; previously the shell had no collision and
   a player would fall through the floor (gap found during the A-2
   walkthrough, tracked on issue #2 before WB-020 picked it up).


