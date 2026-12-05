# WB-039 Design — Confirm build options + 2D battlemap generation

**Status:** design note, 2026-12-05 — owner-directed. The Confirm page's
single Build button becomes a Build options row: `Build: [Map] [3D
Scene]`. 3D Scene is the existing godot build flow unchanged; Map sends a
prompt to the image backend (Iguana Studio / ComfyUI) and produces a 2D
TTRPG battlemap PNG. Design + spec only — implementation is a future
release (after the beta).

## Problem

The Confirm page offers one build path: the 3D godot scene. For
table-top use the owner wants a generated 2D battlemap of the same
scene — same prompt, same inventory — as a PNG. The image prompt must be
assembled from everything we know (not just the user's text), and the
build row should expose both outputs as peers.

## Design

**D-1 — Build options row.** The Confirm header becomes
`Build: [Map] [3D Scene]`. "3D Scene" is the current `wb-build` handler
unchanged (inbox JSON -> watcher -> outbox -> godot project). "Map"
starts a new async map job. Both buttons disable while their job runs
and report through the existing status banner.

**D-2 — Map prompt assembly is deterministic code, not an LLM rewrite.**
The prompt is assembled from, in order:

1. **The user's prompt text** (the generation prompt, verbatim) — the
   seed of the description.
2. **Scene-derived object sentences** — one natural-language clause per
   scene object, derived from the RESOLVED scene (not a prompt diff):
   pane-added objects are already in the scene, so they are included
   automatically. Wall-mounted objects name their wall and relative
   position ("a large tapestry on the south wall, toward the west
   corner"); floor objects name rough placement ("in the middle of the
   room", "near the northeast corner", "beside the reading chair").
   Object prose comes from a per-type phrase table in code
   (`catalog` record gains an optional `map_phrase` field later; phase 1
   uses the type name + placement).
3. **Light-source atmosphere phrases** — typed light objects
   interpolate mood text: fireplace -> "with a cheery fire burning on
   the hearth", torches/sconces -> "lit by wall torches", chandelier ->
   "under a glowing chandelier". No light objects -> "daylight through
   the windows" (or dim interior if no windows).
4. **The fixed style suffix** — "Generate a 2D plan view map of <room
   size> in the style of a D&D battlemap for a table-top gaming session.
   The map must be in color using a fantasy style of artwork and
   objects." Room size converts meters -> feet (the schema stores
   meters; the battlemap convention is feet).
5. **The user's extra-context field** — a small optional textarea on the
   Confirm page ("Map notes:") appended verbatim last, so the user can
   add style/mood/context without touching the scene.

**D-3 — The 5-foot grid is a programmatic overlay, not model art.**
LLM-drawn grids are unreliable at exact scale. After the image returns,
code draws the grid: spacing = round(room_feet / 5) cells across the
image's larger dimension, thin lines at low opacity over the art
(PIL/post-pass). The image is requested at a resolution divisible by the
cell count where the backend allows it.

**D-4 — Image backend abstraction.** An `ImageClient` contract:
`submit(prompt, *, width, height, seed) -> job_id`, `poll(job_id) ->
status`, `fetch(job_id) -> png bytes` — the same external-service
discipline as the KoboldCPP/Fortuna clients (validated endpoint from
env, timeouts, one retry on transient failure, graceful degradation with
a user-visible note). Phase 1 adapter: **ComfyUI direct** (workflow
template + `/prompt` submit, `/history` poll, `/view` fetch), env-configured
(`COMFYUI_BASE_URL`, workflow file). An Iguana Studio adapter can slot in
later behind the same contract — which adapter is default is an open
question.

**D-5 — Job lifecycle mirrors the builder.** Map button -> submit ->
button disabled with "map: rendering…" -> poll (long timeout; image gen
is slow) -> fetch PNG -> overlay grid -> display on the Confirm page and
persist. Failures re-enable the button and surface the backend's error
in the status banner; the scene is never blocked by a map failure.

**D-6 — The map is a lineage artifact.** The PNG lands in the project
folder as `map/<slug>-<stamp>.png` (timestamped like the drawio/PNG
snapshots — never overwritten), referenced by the history record, so it
restores with the lineage like the other artifacts.

## Open questions (for Bill)

1. Default checkpoint/workflow for the ComfyUI adapter (SDXL-class
   battlemap-friendly model?) and image resolution (2048x2048?).
2. Should the assembled map prompt be shown/editable before generation
   (phase 2) or fire as-is (phase 1)?
3. ComfyUI direct vs Iguana Studio as the default adapter.
4. Should the drawio pane's map (WB-035) and the generated battlemap be
   linked (e.g. the battlemap as the pane background)? Deferred.

## Out of scope

Editing the generated map in the plan pane; video/animation (Iguana
Animate); per-object sprite generation; prompt templates per game
system (phase 2+).
