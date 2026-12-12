# WB-039 Spec — Confirm build options + 2D battlemap generation

Design: `design-wb-039-battlemap-generation.md`. Scope: the Confirm page
gains `Build: [Map] [3D Scene]`; Map generates a TTRPG battlemap PNG
from a deterministically assembled prompt via the image backend.
**Deferred until after the beta release.**

## R-1 — Build options row

- **R-1.1** — The Confirm header renders `Build:` followed by two
  buttons, `Map` and `3D Scene` (the old single `wb-build` button is
  replaced, its handler preserved).
- **R-1.2** — "3D Scene" runs the existing build flow unchanged
  (`_send_to_builder`), including the WB-036 stale-build poll filter.
- **R-1.3** — Each button disables independently while its job runs;
  failures re-enable and surface the error in the status banner. A map
  failure never blocks the 3D build and vice versa.

## R-2 — Map prompt assembly (deterministic)

- **R-2.1** — Assembly order: user prompt text, scene-derived object
  sentences, light-source atmosphere phrases, fixed style suffix, user
  extra-context ("Map notes") verbatim last.
- **R-2.2** — Object sentences derive from the RESOLVED scene objects
  (type, wall anchor, offset, floor position) — pane-added objects are
  included automatically; the prompt text is never diffed.
- **R-2.3** — Placement prose: wall mounts name the wall + relative
  position along it (west/middle/east thirds -> "toward the west end" /
  "centered" / "toward the east end"); floor objects name coarse
  placement (center quadrant, named corners, "beside <nearest named
  object>" for associations).
- **R-2.4** — Light interpolation table (code): fireplace -> "with a
  cheery fire burning on the hearth"; torch/sconce -> "lit by wall
  torches"; chandelier -> "under a glowing chandelier"; no light
  objects -> "in daylight" (windows present) or "in dim lamplight".
- **R-2.5** — Style suffix (fixed): "Generate a 2D plan view map of a
  <length> by <width> foot room in the style of a D&D battlemap for a
  table-top gaming session. The map must be in color using a fantasy
  style of artwork and objects." Room meters convert to feet (1 m =
  3.28084 ft, rounded).
- **R-2.6** — The user's "Map notes" textarea (Confirm page) is optional
  and appended verbatim; empty means omitted.
- **R-2.7** — Assembly is a pure function
  `build_map_prompt(prompt, scene_dict, map_notes) -> str`, unit-tested
  with the Wizard's Study fixture (the owner's example prompt is the
  model output to approximate).

## R-3 — Grid overlay

- **R-3.1** — After fetch, code draws the 5-foot grid: cells =
  round(room_feet_x / 5) across, round(room_feet_z / 5) down, scaled to
  the image's dimensions; thin low-opacity lines (PIL post-pass).
- **R-3.2** — The overlay is deterministic (same PNG + room size ->
  byte-identical output) and its geometry is unit-tested without the
  backend (synthetic PNG in, expected line positions out).

## R-4 — Image backend client

- **R-4.1** — `ImageClient` contract: `submit(prompt, *, width, height,
  seed) -> job`, `poll(job) -> status`, `fetch(job) -> bytes`;
  endpoint/adapter from env (`IMAGE_BACKEND`, `COMFYUI_BASE_URL`,
  workflow template path).
- **R-4.2** — External-service discipline: endpoint validated at submit,
  request timeouts, ONE retry on transient failure, degradation
  surfaced as a user-visible note (no crash, no blocked UI).
- **R-4.3** — Phase 1 adapter: ComfyUI direct (`/prompt` submit,
  `/history` poll, `/view` fetch). The Iguana Studio adapter is future
  work behind the same contract.
- **R-4.4** — The backend is treated as optional: if unreachable, the
  Map button reports availability and the rest of World Builder is
  unaffected (health check includes the image backend, clearly labeled).

## R-5 — Job lifecycle

- **R-5.1** — Map submit -> poll -> fetch mirrors the builder's
  sent->built pattern (status banner progress, long poll timeout sized
  for image generation).
- **R-5.2** — The assembled map prompt is logged with the job (like the
  builder's inbox record) so failures are diagnosable against exactly
  what was sent.

## R-6 — Artifact persistence

- **R-6.1** — The PNG (with grid overlay applied) saves to
  `<project_dir>/map/<slug>-<stamp>.png` — timestamped, never
  overwritten (snapshot convention).
- **R-6.2** — The map is displayed on the Confirm page after generation
  and restored with the lineage's history record like the drawio/PNG
  artifacts.

## R-7 — Tests

- **R-7.1** — Offline prompt assembly (R-2.7): user text + object
  sentences + light phrases + suffix + notes ordering; meters->feet
  conversion; empty-notes omission.
- **R-7.2** — Grid overlay geometry (R-3.2) on a synthetic PNG.
- **R-7.3** — Backend client against a stub HTTP server: submit/poll/
  fetch happy path, timeout, one-retry, degraded-unreachable.
- **R-7.4** — UI row: both buttons render, independent disable/re-enable
  (Pyodide harness like test_wb035_plan).
- **R-7.5** — Existing suites stay green; the 3D path is untouched.

## Acceptance

A-1 (offline): all R-7 tests pass. A-2 (live, owner-run): from the
Wizard's Study lineage, Map produces a color fantasy battlemap PNG with
a correctly scaled 5-foot grid, showing the study's objects (window,
wood stove, rug, reading chair + table, tapestry, portrait, three
braziers), saved under the project's `map/` folder and displayed on
Confirm; 3D Scene builds exactly as before.

## Out of scope

Map editing in the plan pane; video (Iguana Animate); per-object
sprites; per-game-system prompt templates; Iguana Studio adapter
(contract defined, adapter later).

## R-8 — Integration hardening (amendment 2026-12-06)

Design amendment in `design-wb-039-battlemap-generation.md` (D-7–D-12),
from a review of npc_maker's live ComfyUI integration. The phase-1
adapter **ports npc_maker's `services/comfy/`** client and graph builder
rather than starting from the bare R-4 contract.

- **R-8.1** — Pre-flight: before submit, `GET /object_info/<Loader>` for
  each loader kind the workflow needs; a missing file raises
  `NotInstalled` and the job falls back to the configured fallback
  workflow; with no fallback configured, the Map button reports the
  missing model and the rest of World Builder is unaffected.
- **R-8.2** — Cancel: the job's cancel hook dequeues (`POST /queue`
  delete) or interrupts (`POST /interrupt`) its own prompt_id only;
  the failure and timeout paths interrupt before returning.
- **R-8.3** — Lost-job detection: consecutive polls finding the prompt
  in neither history nor queue fail the job as "ComfyUI lost the
  drawing" rather than waiting for the timeout.
- **R-8.4** — GPU turn: the draw holds the process-wide GPU lock shared
  with KoboldCPP calls (the npc_maker `services/gpu.py` pattern).
- **R-8.5** — Provenance JSON saved beside the PNG: seed, positive
  prompt, model family and checkpoint, workflow id, created_at.
- **R-8.6** — The client accepts an injectable HTTP transport; R-7.3's
  stub server exercises the real client code, not a mock of it.
- **R-8.7** — Offline tests extend R-7.3 with: pre-flight missing-file +
  fallback, cancel/interrupt, lost-job detection, history-forget.

Acceptance A-1 extends accordingly: all R-7 **and R-8** offline tests
pass.

## R-9 — Alignment amendment (2026-12-09): WB-040/041/042 integration

Design amendment D-13–D-19 in `design-wb-039-battlemap-generation.md`.
Where R-9 conflicts with R-1–R-8, R-9 wins.

- **R-9.1 — Build row (refines R-1).** The Confirm stage's single
  `wb-build` button (`appcode/wb.py`) renders as `Build:` + two buttons,
  `Map` and `3D Scene`. "3D Scene" keeps `_send_to_builder` unchanged
  (including the WB-036 stale-build poll filter). Each button disables
  independently; a map failure never touches the 3D path (R-1.3 stands).
- **R-9.2 — One GPU lock (refines R-8.4).** The map draw holds the same
  process-wide lock as creator model calls — one shared `asyncio.Lock`
  ported from npc_maker's `services/gpu.py` shape, replacing any
  second-lock plan. Map waits behind an in-flight interview step and vice
  versa; `appcode/bff/creator.py`'s `_STEP_LOCK` joins this regime.
- **R-9.3 — Artifact conventions (refines R-6).** The battlemap saves to
  `<project_dir>/map/<slug>-<stamp>.png` with its provenance JSON beside
  it (R-8.5). It is a first-class Files-tree group, **not** a
  `drawio/map-N.png` twin (WB-041's twins remain derived snapshots of the
  plan pane export). Project deletion removes `map/` with the folder.
- **R-9.4 — Page-local job (refines R-5).** The map job uses the page's
  status-banner job pattern (submit → disabled-with-progress → done or
  error). It is not a `/api/v1` resource in this phase; external map
  generation is future additive work (alongside WB-043).
- **R-9.5 — Backend reachability (new).** `COMFYUI_BASE_URL` joins the
  container env (default `http://host.containers.internal:8188`, the
  narrative_engine pattern) in `run-podman.sh`/compose. An unreachable
  backend shows the WB-020 offline note; no retry spiral, no auto-start,
  the rest of World Builder unaffected (R-4.4 stands).
- **R-9.6 — Code layout (refines R-4/R-8).** The ported npc_maker ComfyUI
  client + graph builder live in `engine/comfy/`
  (`client.py`, `graphs.py`, workflow template); `engine/mapgen.py` holds
  prompt assembly (`build_map_prompt`, R-2.7) and the grid overlay
  (R-3.1). `pillow` is added to the container dependencies for the
  overlay only.
- **R-9.7 — Tests (extends R-7/R-8.7).** The fake ComfyUI server ports as
  `tests/fake_comfy_server.py`; the offline suite runs the real
  `engine/comfy/` client against it (submit/poll/fetch, pre-flight
  missing-file + fallback, cancel/interrupt, lost-job detection,
  degraded-unreachable). R-7.1/R-7.2 (assembly + grid geometry) and
  R-7.4 (UI row) are unchanged in substance.

A-1 extends again: all R-7, R-8 and R-9 offline tests pass. A-2 is
unchanged (owner live run from the Wizard's Study lineage).

## R-10 — ControlNet conditioning (amendment 2026-12-12): layout from geometry

Live-run findings (owner review of the first battlemaps): prompt-only
conditioning cannot hold a top-down orthographic composition — the object
sentences pull the model toward a perspective room interior ("flattened
dollhouse"), and with the sentences removed the model invents an unrelated
building. The layout must come from geometry.

- **R-10.1 — Control image: the project's drawio plan PNG.** The control
  sketch is the project's newest `drawio/*.png` snapshot (the WB-041 twin —
  the plan view the owner already accepted), uploaded to ComfyUI per job
  (`POST /upload/image`). A project without a drawio PNG falls back to the
  prose-only path (R-2 assembly unchanged) with the fallback recorded in
  the provenance JSON.
- **R-10.2 — ControlNet model, env-configured.** `WB_MAP_CONTROLNET` names
  the control-net file (ComfyUI `ControlNetLoader`); `WB_MAP_CONTROL_STRENGTH`
  (default 0.75) scales `ControlNetApply`. Pre-flight checks the file
  (R-8.1 discipline). Unset = prose-only path.
- **R-10.3 — Prompt simplification under control.** With a control image,
  the object sentences are dropped (the sketch carries placement; the
  sentences fight it) — the prompt keeps the verbatim seed, atmosphere
  phrases, and the style suffix.
- **R-10.4 — Strict guard.** The style suffix gains the single-room guard:
  exactly one room, a single enclosed area, nothing outside the walls, no
  additional rooms or buildings — the owner's "only what is asked for"
  rule, in both the prose-only and control paths.
- **R-10.5 — Grid ghosting accepted, watched.** The drawio PNG carries its
  own grid layer; at moderate strength it may ghost into the art. Accepted
  for phase 1; if it proves intrusive, the fallback is a grid-free control
  sketch rendered from the scene JSON (deferred, not built now).
- **R-10.6 — Provenance.** The provenance JSON records the controlnet
  model, strength, and the control image's project-relative path.
- **R-10.7 — Tests.** Control-graph shape (LoadImage → ControlNetLoader →
  ControlNetApply → KSampler); the fake ComfyUI server gains
  `/upload/image` and a ControlNetLoader entry; the offline client suite
  runs the upload + control happy path and the no-drawio fallback.

A-1 extends: all R-7/R-8/R-9/R-10 offline tests pass. A-2 unchanged.


