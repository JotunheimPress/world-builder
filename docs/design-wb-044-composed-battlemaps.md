# Design — WB-044: Composed battlemaps (icon library + assembly)

**Status:** design note, 2026-12-12 — owner-directed pivot from full-frame
generation. Spec next, mirrored to a discussion issue before code.
**Related:** WB-039 (full-frame path — remains as an alternate mode),
WB-025 (catalog types), WB-004 (asset library conventions), WB-035 (plan
geometry), the ComfyUI port (`engine/comfy`).

## Problem

Live runs through WB-039's full-frame path (drawio-ControlNet and
scene-sketch variants) keep losing to the diffusion prior: perspective
room interiors instead of top-down maps, invented rooms, objects the
plan can't account for, label/geometry mismatches. The owner's verdict:
*we will always be fighting the LLM generation on this path*. The model's
real strength is making **one object** look good — not composing a scene.

## Decision — two layers: the model textures, we compose

**D-1 — Icons are generated per *type*, not per scene.** For each catalog
type (WB-025 tags: table, chair, fireplace, door, window, painting, torch,
sconce, shelf, barrel, crate, bench, plant, rug, chandelier, mirror, …),
ComfyUI draws one top-down icon (SDXL base + battlemap LoRA): the object
centered on a solid chroma background, game-asset framing. Generation is
one-time per type; the library grows with every new scene and every icon
is ours (no licensing).

**D-2 — The icon library lives under the user data root** (the WB-004
asset-library convention): `library/icons/<type>.png` + `<type>.json`
provenance (seed, prompt, model, created_at). RGBA, background removed,
trimmed to the object's bounding box, longest side ≈ 256 px. Library
entries are *current by type* — re-rolling an icon replaces it for all
future maps (a map's provenance records which icons it used, so older
maps stay diagnosable).

**D-3 — Normalization is deterministic code** (`engine/icons.py`): sample
the chroma color from the corners, remove near-background pixels to alpha,
alpha-trim, downscale. No model call.

**D-4 — Assembly is deterministic code** (`mapgen.assemble_battlemap`):
1. **Floor** — a generated floor-texture tile (per material word:
   wood/stone/…) tiled edge-to-edge at exact scale.
2. **Grid** — the existing programmatic 5-ft overlay (R-3), exact.
3. **Walls** — thick boundary rectangle from the room size; **doors**
   cut as gaps in the wall at their resolved anchors; **windows** drawn
   as lighter wall marks.
4. **Icons** — pasted (RGBA) at each object's resolved position, scaled
   from its world footprint (scale × primitive-class size), clipped to
   the room.
5. **Labels** — numbered chips + legend via `label_map(frame="sketch")`:
   the assembly uses `sketch_geometry`, so chips sit **exactly** on the
   icons they name — the mapping is ours, not the model's.
6. Output: flattened PNG (+ the labeled twin), provenance JSON listing
   the icon versions used.

**D-5 — The floor texture is the one full-bleed model call left**:
a seamless top-down material tile (wood/stone/dirt per the scene's
material words), generated like an icon and tiled. Seams are acceptable
v1; the references the owner collected (`models/references/`) drive
IP-Adapter styling of icons and floor tiles next.

**D-6 — The WB-039 full-frame path remains**, env-selected
(`WB_MAP_CONTROL_SOURCE=drawio|sketch` stands); the composed path is a
new mode, not a replacement — A/B evidence preserved.

**D-7 — Unknown types degrade gracefully**: no library icon for a type →
generate on demand (the Map job may spend extra GPU turns) or fall back
to the generic footprint chip; never fail the map.

## The pipeline at run time

Map button → library check (icons present per type?) → missing icons
generated + normalized (GPU turns, one at a time) → assembly (pure code,
milliseconds) → labeled twin + provenance → Confirm. Total GPU cost
trends to zero as the library fills.

## Phases

- **Phase 0 — close the styled-plan experiment**: one img2img draw of the
  drawio PNG (denoise ~0.45) to close the "only style it" idea with data.
- **Phase 1 — icon pipeline**: `engine/icons.py` (prompt template,
  normalization, library store) + batch generation of the Wizard's
  Study's types.
- **Phase 2 — assembly**: `assemble_battlemap` + tests; live Wizard's
  Study map; owner visual check (labels will sit exactly on icons).
- **Phase 3 — UI/job integration**: the Map button grows a mode switch
  and a "regenerate icon" affordance; the Files tree shows `library/`.

## Open questions

1. Floor tile seams: acceptable, or a second generated pass to blend?
2. Icon style lock: one style per ecosystem (the references') or
   per-project styles?
3. Wall thickness source: fixed world value (0.2 m) or per-scene?
