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

## Amendment 2026-12-06 — integration details from npc_maker

A review of npc_maker's live ComfyUI integration (`services/comfy/
client.py` + `graphs.py`, `services/gpu.py`, `services/jobs.py`)
against this design showed behaviours the D-4/D-5 contract as written
lacks. The phase-1 adapter is a **port of npc_maker's stack** — same MIT
ecosystem, same backend protocol, already proven against the live
service — amended with:

- **D-7 — Model-file pre-flight and fallback.** Before queueing, the
  adapter asks ComfyUI what is installed (`/object_info/<Loader>`) and
  checks every file the workflow loads; a missing model falls back to a
  configured fallback workflow rather than failing the job (npc_maker's
  preset-fallback pattern).
- **D-8 — Cancel means interrupt.** Cancelling a map job takes the
  prompt off ComfyUI's queue if it is waiting and interrupts it if it is
  drawing — ComfyUI only ever interrupts the prompt named, never another
  app's. A failed or timed-out job interrupts too, before the GPU is
  handed back.
- **D-9 — Lost-job detection.** Several consecutive polls that find the
  prompt in neither history nor queue mean ComfyUI restarted and dropped
  it: the job fails with that reason instead of hanging to the timeout.
- **D-10 — One GPU turn.** Every draw — like every text generation —
  holds the process GPU turn (the npc_maker `services/gpu.py` pattern),
  so World Builder never stacks two loads on the GPU alongside NPC Maker
  and Iguana Studio doing the same.
- **D-11 — Provenance with the artifact.** The seed, the assembled
  prompt, and the model family/checkpoint are saved as a small JSON
  beside `map/<slug>-<stamp>.png`, so any map is regenerable and every
  failure is diagnosable against exactly what was sent.
- **D-12 — Test transport.** The client takes an injectable HTTP
  transport; offline tests run against a fake ComfyUI server (npc_maker's
  `tests/fake_comfy_server.py` pattern), no GPU needed.

This resolves open question 3: ComfyUI direct is the phase-1 default
because that is what the port gives us; an Iguana Studio adapter can
still slot in behind the same contract later.

## Amendment 2026-12-09 — alignment with WB-040/041/042

The design above predates WB-040 (guided scene generation), WB-041 (Files
tree) and WB-042 (the API + job patterns). This amendment aligns it
(D-13–D-19); the matching spec amendment (R-9) in
`spec-wb-039-battlemap-generation.md` is authoritative where it conflicts
with R-1–R-8.


- **D-13 — Build row location.** The single `wb-build` button
  (`appcode/wb.py`, the Confirm stage of the scene screen — Accept →
  Confirm → Build) becomes the `Build: [Map] [3D Scene]` row at the same
  DOM location. "3D Scene" keeps the existing `_send_to_builder` handler
  unchanged; Map gets its own handler.
- **D-14 — One GPU lock, concretely.** R-8.4's "process-wide GPU lock"
  is the creator step lock's regime: one shared `asyncio.Lock` guards
  creator model calls *and* map draws (the `_STEP_LOCK` docstring in
  `appcode/bff/creator.py` anticipates exactly this). Port npc_maker's
  `services/gpu.py` shape as the shared turn holder.
- **D-15 — Artifact tree.** `map/<slug>-<stamp>.png` (+ provenance JSON)
  is a first-class project folder: the WB-041 Files tree shows it as its
  own group automatically; it is **not** a `drawio/map-N.png` twin (those
  remain derived snapshots of the plan pane). Project deletion removes
  `map/` with the folder, as with every other group.
- **D-16 — Page-local job, not an API job.** The map job runs through the
  page's status-banner job pattern (R-5) — it is *not* a `/api/v1`
  resource in this phase. Exposing map generation to external apps is a
  future additive extension alongside WB-043.
- **D-17 — Container reachability.** World Builder runs in Podman;
  ComfyUI binds host loopback. Env plumbing follows the narrative_engine
  pattern: `COMFYUI_BASE_URL` defaults to
  `http://host.containers.internal:8188`, set in `run-podman.sh` /
  compose env. An unreachable backend surfaces per the WB-020 posture
  (clear offline note, no retry spiral, no auto-start).
- **D-18 — Code home.** The ported ComfyUI client + graph builder live in
  `engine/comfy/` (world-builder has no `services/` package);
  `engine/mapgen.py` holds prompt assembly (R-2) and the grid overlay
  (R-3). PIL joins the container deps for the overlay.
- **D-19 — Tests.** The fake ComfyUI server ports as
  `tests/fake_comfy_server.py` (npc_maker's pattern); R-7.3/R-8.7 run the
  real client code against it.

