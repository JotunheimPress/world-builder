# WORLD-BUILDER task status

> **Updated 2026-11-05** after the submodule sync (ai-stack, ai-story-maker,
> companion, iguana_studio, pantheon). Changes: WB-015 reworked (dedicated LLM
> is impossible on the 12 GB dev host), WB-008 acceptance extended (context
> budgeting + reasoning strip), and new tasks WB-016 (Rhapsode scene adapter),
> WB-017 (frontend framework decision), WB-018 (scene-JSON eval harness).
>
> **Updated 2026-11-07** planning session. Changes: WB-017 **decided** —
> World Builder converts to pytincture + wapyt; remaining work is library
> review and a conversion plan. WB-016 reframed around a canonical internal
> `SceneDescription` schema with three input adapters (standalone prompt,
> Rhapsode, scene-edit instruction) — standalone use is a first-class path,
> Rhapsode is one adapter among several. New task WB-019 (LLM-driven scene
> modification with patch/delta grammar). WB-013 marked completed. WB-007's
> ai-story-maker SPA copy-list annotated as superseded by the WB-017 decision.
> The universal installer is now tracked separately in
> `docs/task_status_installer.md` + `docs/installer-architecture.md`.

## Scope

Tasks specific to the `world-builder` repository: text-to-scene generation,
Godot 4 scene building, Meshy.ai 3D model integration, and future integration
with Rhapsode and The Spire VR runtime.

## Completed tasks

| ID | Task | Completed |
|---|---|---|
| WB-DISC-001 | Initial architecture discussion: scope, relationship to Narrative Engine, LLM reuse, Meshy integration, host-side Godot builder | ✓ |
| WB-001 | Finalize scene format and PACK file export | ✓ |
| WB-003 | Document shared-LLM behavior and request queuing | ✓ |
| WB-004 | Design asset pipeline and storage | ✓ |
| WB-005 | Define authentication, multi-user, and network model | ✓ |
| WB-007 | Create `world-builder` repository skeleton | ✓ |
| WB-013 | Create `docs/world-builder-architecture.md` | ✓ |
| WB-014 | Create `docs/task_status_world-builder.md` | ✓ |

## Open tasks

| ID | Task | Priority | Depends on | Blocks |
|---|---|---|---|---|
| WB-002 | Design editor toolset for non-Godot users | P3 | WB-001 | — |
| WB-006 | Document OpenSim reference findings | P3 | WB-001 | WB-002 |
| WB-008 | Implement text-to-JSON prompt builder and GBNF grammar | P1 | WB-003, WB-004, WB-007, WB-016 | WB-009, WB-018, WB-019 |
| WB-009 | Implement FastAPI service and pytincture + wapyt front-end | P1 | WB-005, WB-008, WB-017 | WB-010, WB-012 |
| WB-010 | Implement host-side Godot builder and project template | P1 | WB-004, WB-009 | WB-011 |
| WB-011 | Integrate Meshy.ai synchronous model generation | P2 | WB-004, WB-010 | — |
| WB-012 | Register World Builder in `ai-stack/stack` | P2 | WB-009 | — |
| WB-015 | Evaluate dedicated world-builder LLM | P5 | WB-009, WB-018 | — |
| WB-016 | Define canonical `SceneDescription` schema + Rhapsode adapter | P2 | WB-003 | WB-008, WB-019 |
| WB-017 | Adopt pytincture + wapyt frontend (library review + conversion plan) | P1 | WB-005 | WB-009 |
| WB-018 | Create scene-JSON eval harness | P2 | WB-008 | WB-015 |
| WB-019 | Design LLM-driven scene modification (edit-instruction → patch/delta) | P2 | WB-008, WB-016 | WB-009 |

## Task details

### WB-001 — Finalize scene format and PACK file export
- **Priority:** P1
- **Status:** Completed — decisions captured in `docs/world-builder-architecture.md` §4.4.
- **Description:** Hierarchical JSON node tree, included data (lighting, camera,
  player spawn, navigation, collision), output file layout (`.tscn`, `.scn`,
  `.pack`), asset folder structure, scene ID vs human-readable label, and
  `.pack` export mechanism (`--export-pack` CLI preset).
- **Cross-references:** Depends on WB-DISC-001. Blocks WB-004, WB-005, WB-006.
- **Acceptance:** The JSON schema and output directory layout are documented.

### WB-002 — Design editor toolset for non-Godot users
- **Priority:** P3
- **Description:** Decide whether the editor is a web app, desktop app, or VR
  interface; which editing operations are needed in the first phase; and how
  the editor loads a `.pack` file back from Godot.
- **Cross-references:** Depends on WB-001.
- **Acceptance:** A brief design note exists describing the editor UX and
  loading mechanism.

### WB-003 — Document shared-LLM behavior and request queuing
- **Priority:** P1
- **Status:** Completed — documented in `docs/world-builder-architecture.md` §4.1.
- **Description:** Document that World Builder uses the shared KoboldCPP
  backend and the same GGUF model as Rhapsode, and that requests are therefore
  serialized through a single queue. Explain when a dedicated world-builder LLM
  might be considered.
- **Cross-references:** Depends on WB-DISC-001. Blocks WB-008.
- **Acceptance:** The architecture doc describes shared-LLM behavior and
  queuing.

### WB-004 — Design asset pipeline and storage
- **Priority:** P1
- **Status:** Completed — decisions captured in `docs/world-builder-architecture.md` §4.2 and §9.
- **Description:** Define where 3D models, materials, textures, and sounds live;
  how Meshy-generated models are stored, deduplicated, and referenced; how the
  asset library manifest is structured; and how scene projects copy or symlink
  assets from the library.
- **Cross-references:** Depends on WB-001. Blocks WB-008.
- **Acceptance:** Asset paths, manifest schema, and storage conventions are
  documented.

### WB-005 — Define authentication, multi-user, and network model
- **Priority:** P2
- **Status:** Completed — decisions captured in `docs/world-builder-architecture.md` §6.
  *(Note 2026-11-05: §6 was extended after the sync — mutating endpoints must
  enforce same-origin JSON writes (pytincture baseline), and the all-interfaces
  bind should gain the iguana_studio-style LAN-aware Host check rather than
  blanket trust.)*
- **Description:** Decide whether World Builder is single-user/no-auth like
  Rhapsode and Iguana Studio, or multi-user like Companion, and whether it
  binds to all interfaces or loopback only. Decide how the Meshy API key is
  stored and protected.
- **Cross-references:** Depends on WB-001. Blocks WB-009.
- **Acceptance:** Security model section of the architecture doc is filled in.

### WB-006 — Document OpenSim reference findings
- **Priority:** P3
- **Description:** Review the downloaded OpenSim repository and extract relevant
  patterns for scene editing, region management, and asset handling that could
  inform World Builder's editor design.
- **Cross-references:** Depends on WB-001. Blocks WB-002.
- **Acceptance:** A short notes file exists summarizing useful OpenSim patterns
  and what to avoid.

### WB-007 — Create `world-builder` repository skeleton
- **Priority:** P1
- **Status:** Completed.
- **Description:** Create the new repo with `README.md`, `CLAUDE.md`,
  `.gitignore`, `Containerfile`, `run-podman.sh`, `compose.yaml`, `main.py`,
  `run.py`, `models/`, `services/`, `templates/`, `static/`, and
  `godot_builder/` directories.
- **Cross-references:** Depends on WB-DISC-001. Blocks WB-008.
- **Acceptance:** The repo can be cloned and the dev launcher starts without
  errors.
- **Bootstrap approach:** The umbrella intentionally repeats proven patterns.
  Copy the following files from `ai-story-maker` as the starting skeleton,
  then strip or adapt the Rhapsode-specific pieces:
  *(Note 2026-11-07: the SPA-related copies below are **superseded** by the
  WB-017 decision — the `templates/` + `static/` SPA skeleton will be replaced
  by a pytincture + wapyt `appcode/` + `service.py` front-end. The container,
  launcher, and requirements copies remain valid starting points.)*
  - `ai-story-maker/main.py` — FastAPI app + Jinja2 shell + `StaticFiles` +
    lifespan handler. Keep health checks; remove story/RPG routes.
  - `ai-story-maker/run.py` — uvicorn dev launcher with hot reload.
  - `ai-story-maker/Containerfile` — `python:3.12-slim` image layout.
  - `ai-story-maker/run-podman.sh` — build/run on `ai-net` with data mounts
    and backend URL env vars.
  - `ai-story-maker/compose.yaml` — Podman Compose equivalent.
  - `ai-story-maker/.containerignore` — ignore `data/`, caches, docs,
    orchestration files.
  - `ai-story-maker/templates/index.html` — SPA shell structure; replace
    panels with scene-generation UI.
  - `ai-story-maker/static/css/style.css` — dark-theme starting CSS.
  - `ai-story-maker/static/js/app.js` — `api()` wrapper, SSE line reader,
    global `state` object, modal toggles.
  - `ai-story-maker/requirements.txt` — FastAPI/uvicorn/httpx/Pydantic/Jinja2
    base set.
  - Also reference `companion/run-podman.sh` for TZ derivation and the
    `--network=ai-net` fallback pattern.
  Files that must be world-builder-specific rather than copied:
  - `services/prompt_builder.py`
  - `services/meshy.py`
  - `models/schema.py`
  - `godot_builder/`
  - `templates/godot_project/`
  - `data/library/manifest.json`

### WB-008 — Implement text-to-JSON prompt builder and GBNF grammar
- **Priority:** P1
- **Description:** Build the KoboldCPP prompt and GBNF grammar that emits a valid
  JSON scene description from a text prompt. Define Pydantic models for rooms,
  objects, lights, player spawn, navigation, and collision.
- **Cross-references:** Depends on WB-003, WB-004, WB-007. Blocks WB-009,
  WB-018.
- **Acceptance:** A sample prompt can be sent to KoboldCPP and produce valid
  scene JSON.
- **Context budget requirements (added 2026-11-05):** fit the prompt to the
  context window before generation, reserving room for continuation rounds
  (`muninn.context.reply_reserve(…, continue_rounds=3)` pattern), and strip
  reasoning tags (`muninn.text.strip_reasoning` pattern) before GBNF/JSON
  parsing. On the 12 GB host the context window is tight; window-fitting is a
  correctness requirement.
- **Bootstrap approach:** Reuse the existing KoboldCPP native-client pattern
  from `ai-story-maker/rhapsode/llm.py` (grammar + seed + generation recording)
  and the GBNF construction patterns from
  `ai-story-maker/rhapsode/grammar.py`. Adapt Pydantic model conventions from
  `ai-story-maker/rhapsode/models.py` for scene/room/object/lighting schemas.

### WB-009 — Implement FastAPI service and pytincture + wapyt front-end
- **Priority:** P1
- **Description:** Build the FastAPI service with `/api/scenes` and health
  endpoints, plus a pytincture + wapyt web front-end (per the WB-017 decision)
  for submitting prompts, viewing generation status, browsing the asset
  library, and issuing scene-edit instructions (WB-019). The legacy
  `templates/index.html` + `static/js/app.js` SPA skeleton is replaced.
  Mount plain routes (`/api/health`, `/outputs/...`) *in front of* the
  pytincture catch-all, and use name-style imports only
  (`from ui.common import spawn`) for the browser packager.
- **Cross-references:** Depends on WB-005, WB-008, WB-017. Blocks WB-010, WB-012.
- **Acceptance:** The web UI can submit a prompt and receive a scene ID.

### WB-010 — Implement host-side Godot builder and project template
- **Priority:** P1
- **Description:** Create a Godot 4.4 project template and a builder script/CLI
  that watches `SCENE_INBOX`, reads JSON, and writes `.tscn`, `.scn`, and `.pack`
  to `SCENE_OUTBOX`.
- **Cross-references:** Depends on WB-004, WB-009. Blocks WB-011.
- **Acceptance:** Dropping a JSON file into the inbox produces viewable scene
  files.

### WB-011 — Integrate Meshy.ai synchronous model generation
- **Priority:** P2
- **Description:** Add a `services/meshy.py` client that requests 3D models from
  Meshy when the LLM decides primitives are insufficient. Start with synchronous
  calls. Move reusable models into the shared library and update the manifest.
- **Cross-references:** Depends on WB-004, WB-010.
- **Acceptance:** A scene prompt that needs a custom object results in a Meshy
  model downloaded and referenced by the generated scene.

### WB-012 — Register World Builder in `ai-stack/stack`
- **Priority:** P2
- **Description:** Add a `worldbuilder` entry to the `reg()` table in
  `ai-stack/stack` with label, port, kind, and health URL.
- **Cross-references:** Depends on WB-009.
- **Acceptance:** `stack worldbuilder` starts/stops the container correctly.

### WB-013 — Create `docs/world-builder-architecture.md`
- **Priority:** P1
- **Status:** Completed.
- **Description:** Document the architecture decisions made in WB-DISC-001 and
  subsequent tasks.
- **Cross-references:** Depends on WB-DISC-001.
- **Acceptance:** The doc exists in `docs/world-builder-architecture.md` and
  follows the umbrella doc conventions.

### WB-014 — Create `docs/task_status_world-builder.md`
- **Priority:** P1
- **Status:** Completed.
- **Description:** Track World Builder tasks and remaining discussion topics.
- **Cross-references:** Depends on WB-DISC-001.
- **Acceptance:** The doc exists in `docs/task_status_world-builder.md`.

### WB-015 — Evaluate dedicated world-builder LLM
- **Priority:** P5
- **Description (reworked 2026-11-05):** The original framing (a dedicated
  KoboldCPP instance for scene generation) is **physically impossible on the
  12 GB development host** — two models cannot be resident concurrently, and
  swapping the shared model per request would thrash both the queue and VRAM.
  After the beta is working and WB-018 has produced eval data, evaluate only:
  (a) whether a smaller/quantized scene-specialized GGUF in the *same* backend
  slot improves fit-band results, or (b) defer the dedicated-LLM question to a
  larger deployment host. Every outcome must state "verified on 12 GB" and
  avoid Halo-style host assumptions.
- **Cross-references:** Depends on WB-009, WB-018.
- **Acceptance:** A decision note exists recommending whether to keep the
  shared LLM, swap in a specialized model, or defer — with the 12 GB constraint
  stated explicitly.

### WB-016 — Define canonical `SceneDescription` schema + Rhapsode adapter
- **Priority:** P2
- **Description (reframed 2026-11-07):** World Builder is a **standalone
  toolset first** — Rhapsode is one input source among several, not the only
  one. Define an internal canonical scene schema (`models/schema.py`) that is
  a **superset** of Rhapsode's scene state, with three input adapters
  producing it:
  1. **Standalone prompt** — the user types a scene description into the
     front-end; it goes to the ai-stack LLM with the GBNF grammar (the
     primary beta path).
  2. **Rhapsode adapter** — maps Rhapsode's structured scene state (scene
     presence: who is in-scene, exits, player-alone; quest ledger; per-NPC
     witnessed moments, feelings, relationship milestones in
     `ai-story-maker/models/schema.py`, `services/scene.py`,
     `services/quests.py` — see the 2026-11-05 sync) into the canonical
     schema. Uses the same data structures so integration stays trivial.
  3. **Scene-edit instruction** — the edit-instruction path defined by
     WB-019.
  The canonical schema is the foundation for the 3D editor view and the
  edit round-trip regardless of which editor technology wins (WB-002).
  Presence-aware descriptions also reduce VRAM/queue pressure on 12 GB by
  generating only what is in-scene.
- **Cross-references:** Depends on WB-003. Blocks WB-008, WB-019.
- **Acceptance:** The canonical `SceneDescription` Pydantic schema is
  documented and a design note defines the Rhapsode adapter's input mapping
  (Rhapsode schema → canonical schema) and where it lives
  (`services/rhapsode_adapter.py`).

### WB-017 — Adopt pytincture + wapyt frontend (library review + conversion plan)
- **Priority:** P1
- **Status:** **Decided 2026-11-07** — World Builder converts to
  pytincture + wapyt (Python-in-the-browser via Pyodide), following the
  umbrella pattern set by `ai-stack/stack-ui` (2026-10-26) and Iguana Studio
  (2026-10-27).
- **Remaining work:**
  1. Fetch both libraries locally for review. `pytincture==1.0.0` is on PyPI;
     **wapyt is not on PyPI** — it is a wheel built in the `stack-ui`
     Containerfile, so locate its source via that Containerfile (and the
     Pytinc sibling repos referenced in `ai-stack/stack-ui/CLAUDE.md`).
  2. Review and produce a patterns/traps note covering: how `create_app`
     composes, how plain routes coexist with the pytincture catch-all
     (mount order), how the browser packager resolves imports (name-style
     imports only), BFF same-origin write enforcement, and the wapyt widget
     vocabulary.
  3. Produce the conversion plan for the existing `templates/` + `static/`
     skeleton → `appcode/` + `service.py` + `ui/` layout (closest analog:
     `ai-stack/stack-ui/`).
- **Cross-references:** Depends on WB-005. Blocks WB-009.
- **Acceptance:** The libraries are vendored/available locally, the
  patterns/traps note exists, and the conversion plan names every file the
  WB-009 implementation will create.

### WB-018 — Create scene-JSON eval harness
- **Priority:** P2
- **Description:** Add `eval/scene_json/` with fixture prompts (empty room,
  multi-room, NPC-heavy, Meshy-trigger, pathological) measuring grammar-parse
  success and schema validity, mirroring `ai-story-maker/eval/story_memory/run.py`
  and `companion/eval/companion_memory/run.py`. Also catches VRAM-induced
  context truncation failures on the 12 GB host.
- **Cross-references:** Depends on WB-008. Blocks WB-015.
- **Acceptance:** `eval/scene_json/run.py` produces a pass-rate report over the
  fixtures.
- **Note (WB-025 Amendment A planning, 2026-11-18):** the WB UI's post-
  generation row-by-row table reveal is *presentational* — the LLM emits the
  scene as one JSON blob, so per-object progress is not observable. TRUE
  incremental rows require streamed generation (chunked/NDJSON replies, plain
  GET stream per the WB-009 docstring). If streaming generation is ever
  scoped, it belongs here or alongside this ticket so the harness can measure
  streaming latency too; otherwise the staged reveal is the final answer.


### WB-019 — Design LLM-driven scene modification (edit-instruction → patch/delta)
- **Priority:** P2
- **Added:** 2026-11-07 planning session.
- **Description:** Support iterative scene editing through natural language:
  the user sends an instruction such as *"The room isn't large enough. Please
  expand it by 2 meters in all directions, even up."* against an existing
  generated scene. Design the round-trip:
  1. The current canonical `SceneDescription` JSON (WB-016) is fed back as LLM
     context alongside the edit instruction.
  2. The model returns a **patch/delta** (changed/added/removed nodes only)
     rather than a full regeneration — cheaper on the tight 12 GB context
     window and preserves already-downloaded Meshy assets.
  3. The GBNF grammar design must cover both **full regeneration** (initial
     generation path, WB-008) and **patch application** (this task) — decide
     whether patches are a separate grammar or a mode of one grammar, and how
     patch validity is validated (schema diff checks, referential integrity of
     node IDs).
  The front-end (WB-009) exposes this as an edit-instruction box on the scene
  view; the same mechanism serves the future 3D editor panel (WB-002).
- **Cross-references:** Depends on WB-008, WB-016. Blocks WB-009.
- **Acceptance:** A design note defines the patch/delta JSON shape, the
  grammar strategy (separate vs. mode), the validation rules for applying a
  patch, and an example prompt→patch→updated-scene round-trip.


### WB-029 — Ecosystem alignment (frontend.json, container stack, wapyt structure, streamed progress, Fortuna spike)
- **Priority:** P1
- **Added:** 2026-11-19 (submodule-sync review); **Status: SHIPPED** — slices 1-5, commits `795be2a`, `9f50701`, `9362ac1`, `babb89e`, `fea5618`, `4c88275`, `e8e0176`.
- **Description:** Align World Builder with Brian's ai-stack changes: `frontend.json` discovery (port 7880 — moved twice: 7866 collided with narrative_engine, 7867 with Cantinero on Brian's box), World Builder container stack (the old Containerfile/compose/run-podman.sh/main.py were a broken Rhapsode fork), wb.py split into `appcode/ui/` modules + Whimsy themes (re-revised spec-wb-026 D-4: pytincture 1.0.0 supports sibling imports — verified in source; stack-ui runs the same pattern), `@bff_stream` generation progress (spec R-14..R-17), and the Fortuna second-opinion SPIKE (slice 5) whose baseline carries into WB-030.
- **Cross-references:** Issue #16 (discussion, includes the sync findings). Spec: `spec-wb-029-ecosystem-alignment.md`.
- **Acceptance:** All met — WB discoverable by `stack frontends`; container builds World Builder (first real `podman build` still pending as a follow-up); suites green; live browser checks passed per slice.
- **Follow-ups:** wapyt 0.2.0 -> 0.3.1 upgrade (deliberate); legacy `templates/godot_project` stays (WB-010/WB-020).


### WB-030 — Fortuna second reviewer (typed-decision semantic review layer)
- **Priority:** P2
- **Added:** 2026-11-19 (Bill: the scene LLM and Fortuna must run at the same time).
- **Description:** Promote the WB-029 slice-5 spike into the feature: ai-stack's Fortuna (JevK5 4B on llama.cpp, `/v1/systemone`) answers hand-written, subject-gated yes/no + score questions about compact scene facts in ~0.4 s — a semantic review layer the deterministic catalog (WB-025) cannot provide. Concurrent operation is first-class: KoboldCPP and Fortuna run simultaneously (ai-stack already defaults fortuna-q4 2.7 GB on the 4070 sharing VRAM with KoboldCPP); WB never serializes them. Advisory verdicts with an actionable threshold (D2, p >= 0.75, env-tunable); on-demand button + non-blocking auto post-generate; no calls on review edits.
- **Cross-references:** Design: `design-wb-030-fortuna-reviewer.md` (decisions D1-D4). Spec: `spec-wb-030-fortuna-reviewer.md` (R-1 concurrency incl. V-1 VRAM verification, R-2 thresholds, R-3 question-set discipline, R-4 pipeline position, R-5 config, R-6 tests). Baseline: WB-029 slice 5 (`engine/fortuna_review.py`). GitHub: type:requirement issue.
- **Acceptance:** Suites green incl. concurrency/threshold/auto tests; V-1 VRAM numbers recorded; live check on a stack with Fortuna up (auto verdicts in the notes area; Fortuna down = one quiet line).


### WB-031 - Scene history + control-bar rework (UI)
- **Priority:** P2
- **Added:** 2026-11-20 (Bill, after the first intent-mode test runs).
- **Progress (2026-11-22, Manticore side):** user-feedback round implemented;
  suites 223/223 green. Fixed `WallTangentApronPushTest` (WB-034 A-2) which
  had never run green — its fixture lacked the required `navmesh_hint` and
  the fireplace `type` tag, so the wall-tangent slide never engaged (the
  hearth was pushed 1.13 m into the room). Defined the missing `_on_apply`
  and `_on_history_click` handlers (both were registered in `__init__`
  without definitions — the browser-entrypoint crash class). History screen
  now renders per-row Delete + Delete-all + the `built` path, wired to the
  new `DELETE /api/scene/history[/{id}]` endpoints (service tests added);
  `data/scenes_generated/` git-ignored (R-4.3); solver seating falls back to
  any table when the LLM's `count_per` target type mismatches the scene.
  Remaining: live browser check per spec acceptance (flow auto-navigation,
  prompt always visible, Fortuna as notification strings, history restore
  into Plan).
- **Progress (2026-11-22, round 2 — live browser feedback, Manticore side):**
  Generate failed in the container with a masked error. Two root causes, both
  fixed and verified live end-to-end (intent → solver → catalog → scene in
  8.7 s inside the container):
  1. `engine/scene_pipeline.py` hardcoded `DEFAULT_BASE_URL =
     127.0.0.1:5001` — unreachable from inside the container (KoboldCPP is
     `koboldcpp:5001` on ai-net); now reads `KOBOLD_URL` like `engine/llm.py`.
     The WB-032 container smoke test never exercised a real generation, so
     this shipped latent.
  2. `wb.py`/`ui/common.py` imported wapyt's `message` **subpackage** as a
     callable — every notification raised `'module' object is not callable`,
     and the failure toast overwrote the real backend error. Converted to
     `toast(...)` (wapyt 0.3.1 API); `pytincture-api-cheatsheet.md` corrected.
  Also per live feedback: theme picker moved from the sidebar foot (clipped —
  only 4 of 6 swatches visible) to the far right of the header toolbar row
  (spec R-1.4 amended). Two crash classes hit while mounting it: (a) the
  toolbar's `.wapyt-toolbar` host IS the header cell's container, so a cell
  querySelector never matches it — query the document; (b) a missed
  querySelector returns JsNull, never None (WB-026 class) — the mount is
  JsNull-guarded with a setTimeout retry chain and is idempotent. Verified
  in headless Chrome: entrypoint clean, 6 swatches in the toolbar, theme
  click applies + persists. The delete-all vs `data/scenes_outbox/` storage
  question is opened for discussion as jp-parent#47. Suites 223/223 green.
- **Progress (2026-11-22, round 3 — live browser feedback, Manticore side):**
  1. **Auto 2nd opinion always on** (WB-030 R-4.2 amended): the checkbox and
     its localStorage toggle are removed; auto opinions run after every new
     generation (identical prompt still skips).
  2. **Plan "Accept" button** (R-2.2 amended): the plan-screen button is now
     **Accept** ("accept the current scene") → review → Confirm. Fixed the
     duplicate-id bug: the editor pane's per-object Apply had the SAME
     `wb-apply` id as the plan button, so `get_el` bound the editor handler
     to the wrong element; the editor's is now `wb-obj-apply`.
  3. **Build produced no .tscn**: the WB-010 inbox watcher was never running
     in the container — scenes piled up un-consumed in `data/scenes_inbox/`.
     `service.py` now runs the watcher in-process as a daemon thread, gated
     behind `WB_BUILDER_WATCH=1` (set in the Containerfile; tests and bare
     `python service.py` keep the explicit CLI flow). Success auto-navigates
     to History (already spec'd R-2.3 — it just never got a successful build
     to fire).
  4. **History storage** (answered live): `world-builder/data/scenes_generated/`
     on the host, volume-mounted to `/app/data`, git-ignored (R-4.3).
     Delete-all clears it at that moment; every new generation writes a new
     payload, so rows reappear as you generate (retention = 50, R-4.3).
  5. **Parked (future improvement):** a freshly added object drops at a
     default spot and gets lost in the clutter of an existing scene — needs
     a placement affordance (highlight/flash on add, or add-at-spawn view).
- **Playwright:** Brian's browser-test bed is landing in ai_ecosystem (wiki
  documents it) — adoption tracked under WB-031 acceptance tooling.
- **Description:** Three UI changes from live use:
  1. **Scene history** - a user should be able to get back to a scene worked
     on in the past. Generation currently holds exactly one scene (`_LAST`);
     going back requires re-generating. Needs: per-generation persistence
     (scene JSON + prompt + seed + timestamp + Fortuna verdicts + solver
     warnings - the full payload), a `GET /api/scene/history` list endpoint,
     and a UI picker that restores a past scene as the staging scene
     (recomputing the resolved map). Design decisions: storage location
     (`data/scenes_generated/`?), retention count, and whether restoring
     re-asks Fortuna.
  2. **Theme widget to the top bar** - the theme swatches are buried in the
     middle of the page (seed row). Move to the info bar's right side -
     likely a dropdown-style widget; wapyt toolbar constraints to verify.
  3. **Auto 2nd opinion toggle into the 2nd Opinion button** - the checkbox
     is buried in the seed row; fold it into the "2nd Opinion" control in
     the main info bar (e.g. the toolbar button toggles auto mode, pressed
     state = on, with ask-now as the click action - design to confirm).
  4. **Layout mimic of the newest AI Ecosystem UI (Bill, 2026-11-20):** top
     navigation pane (toolbar), LEFT navigation pane (wapyt SidebarConfig
     with screens), main panel - exactly the stack-ui shape (stackui.py:
     add_sidebar + SidebarHeading/SidebarItem, hash-routed screens). WB's
     single-column body becomes sidebar screens.
  5. **Theme widget at the bottom of the LEFT navigation pane** (supersedes
     the earlier dropdown idea) - swatches at the sidebar foot, the way
     stack-ui does it.
  6. **Needs-placement column in the object table** (pairs with WB-034
     follow-up 2): a placed/needs-placement column; rows that need manual
     placement get an ADD button to drop the object into the plan view,
     plus clear UI guidance on completing its placement.
- **Cross-references:** WB-028 (plan-view UI, #15), WB-029 (appcode/ui
  structure), WB-030 (auto second opinion). Spec: `spec-wb-031-ui-flow.md` (R-1..R-6; flow + screens + history +
  Fortuna visibility settled with Bill 2026-11-20).
- **Acceptance:** per spec acceptance - flow auto-navigation live-checked,
  history persists/restores, theme at the sidebar foot, Fortuna as
  notification strings only, suites green.


### WB-034 - Placement fixes: hearth wall-backing, wall-slot allocation (SHIPPED) + follow-ups
- **Priority:** P1
- **Added:** 2026-11-20 (A-2 defect cycle: fireplace/sconce/door interactions).
- **Shipped:** fireplace sign fix (inside the wall face); hearth clear-zone
  inflation; wall-slot allocation (per-wall occupied-span registry, greedy
  largest-free-span-center); wall-tangent apron push (hearth slides along
  the wall, never into the room); push-pair role assignment by movability.
- **Follow-ups (Bill-approved direction, 2026-11-20):**
  1. **Opposite-wall rule**: the prompt says the fireplace is on the wall
     OPPOSITE the main door - the solver must enforce it (fireplaces never
     share a wall with a door; place on the opposite wall when the intent's
     wall conflicts). This removes the hearth/door conflict class entirely.
  2. **Unplaceable objects are not placed**: when the resolver cannot find
     a feasible spot, OMIT the object from the scene and surface it to the
     user (needs-placement list in the payload + object-table column +
     ADD button + guidance) - see WB-031 UI items. Decision: stop
     auto-juggling; fine placement is the human's job in the plan editor
     (the sconce-over-hearth plan projection is ACCEPTED as-is).
  3. Parked: interval-based fitting-gap resolver (place the hearth in the
     nearest span that actually fits) - only if the opposite-wall rule +
     human placement prove insufficient.
- **Cross-references:** A-2 tally on #13 (fix cycle closed 2026-11-20).
- **Acceptance:** opposite-wall rule tested (fireplace + door never share a
  wall); unplaceable objects omitted + surfaced; suites green.


### WB-032 - Public-facing World Builder repo (secrets-scrubbed, MIT)
- **Priority:** P1 (unblocks the public ecosystem Brian is building)
- **Progress (2026-11-20):** BETA GRABBABLE — tagged **v0.1.0**; added to
  ai_ecosystem's frontends.json catalog (port 7880, needs text+decision,
  `stack frontend available` lists it, `stack frontend check` reports
  v0.1.0 up to date). Image build fixed (the blocker): pytincture needs
  Python 3.13+ (was 3.12-slim) and wapyt is not on PyPI — Containerfile now
  mirrors stack-ui's wapyt-from-source stages; container smoke-tested on
  ai-net (health ok, KoboldCPP by name, /wb/ 200). `run-podman.sh
  --build-only` added for the catalog build flow; frontend.json carries
  needs + build per the v1.3 schema. Remaining: secrets audit for PUBLIC
  exposure, MIT LICENSE, public README, sync-path script.
- **Progress (2026-11-22):** beta release head tagged **v0.2.0** (on the
  WB-031 round-3 head) and pushed — `stack frontend check` reports v0.2.0
  up to date. Repo-boundary policy recorded in `.clinerules/standards.md`
  and jp-parent's `type:decision` issue: ai_ecosystem is tracked (never
  tagged; contributions go through Issues), jp-parent is a coordination
  workspace and never a release artifact — release markers live on the
  product repos.
- **Added:** 2026-11-20 (Brian: new public repo for ai_ecosystem under MIT;
  easier to create the public repo fresh than to scrub the existing one).
- **Description:** Create a public-facing World Builder repo from scratch
  (per Brian's recommendation) rather than cleaning history:
  1. **Secrets/content audit** of everything that ships: tokens/paths
     (127.0.0.1, /home/manticore, machine names), personal notes in specs,
     internal cross-references, the `ref/` directory, install logs.
  2. **LICENSE** (MIT, matching ai_ecosystem), a public **README**
     (what World Builder is, prerequisites, quickstart), and a
     **frontend.json** consistent with the ai_ecosystem contract.
  3. **What ships**: engine/, models/, godot_builder/, appcode/, the
     templates/godot_project rig, tests. What stays private: data/ (scenes,
     learned rules, library), internal design/spec/task docs (WB-*),
     .gitignore'd state.
  4. **Reconciliation plan with Brian**: ai_ecosystem will get explicit
     frontend installing and private-frontend support; World Builder is the
     private frontend that installs from the private repo while the public
     repo documents the integration.
- **Cross-references:** WB-033 (wiki docs conversion). Brian's ai_ecosystem
  repo (public, MIT) is the model to follow.
- **Acceptance:** public repo created with scrubbed content, MIT LICENSE,
  README + frontend.json, and a documented sync path private -> public.


### WB-033 - Documentation conversion to public wiki format
- **Priority:** P2 (pairs with WB-032; public repo needs its wiki)
- **Added:** 2026-11-20 (Brian introduced wiki documentation in ai_ecosystem;
  World Builder should mirror it).
- **Description:** Mirror ai-stack's `docs/wiki/` structure in World
  Builder: a **user guide** (what World Builder does, install, generating a
  scene, the plan view, second opinions, troubleshooting) and a **developer
  guide** (architecture: intent->solver->catalog->placement pipeline,
  pytincture/wapyt frontend, BFF conventions, Godot builder handoff) —
  written for the public, derived from our internal design/spec/task docs
  without exposing internal process (WB-* planning, cross-agent notes,
  defect tallies). Publish via the same `publish-wiki.sh` mechanism ai-stack
  uses (Brian's pattern).
- **Cross-references:** WB-032 (public repo), ai_ecosystem `docs/wiki/` (the
  template), `docs/publish-wiki.sh` in ai_ecosystem (the publishing mechanism).
- **Acceptance:** wiki source in the public repo (user + developer guides),
  published to the GitHub wiki, no internal-process content.


### WB-038 - User vocabulary (on-the-fly object types + aliases)
- **Priority:** P1 (recurring friction: every out-of-vocabulary word is a
  code commit today; blocked on the beta release)
- **Added:** 2026-12-05 (owner-directed: "users will keep coming up with
  vocabulary we can't account for").
- **Description:** Make the reserved `learned_dir` rules layer live user
  data: user-authored YAML records in the user root (`vocabulary/*.yaml`)
  flow through records -> CATALOG -> prompt vocabulary -> solver ->
  `apply_catalog` with no code change. Authoring via a small
  `/api/vocabulary` API + Scene-page panel (add/alias/delete; seeded
  records patch-only). **Places stay code-owned** (hand-written
  `placeKind` grammar + solver semantics) — the `corner` place remains a
  separate code follow-on.
- **Design/spec:** `docs/design-wb-038-user-vocabulary.md`,
  `docs/spec-wb-038-user-vocabulary.md`.
- **Cross-references:** WB-037 (corner-place follow-on), WB-036
  (brazier->torch alias as the motivating case), WB-025 (records ->
  CATALOG derivation), user data root (persistence home).
- **Acceptance:** spec A-1/A-2 — offline integration tests green; live:
  add `wood_stove` via the panel, generate a prompt naming it, the scene
  places it; delete it and the prompt warns "no rule record".


### WB-039 - Confirm build options + 2D battlemap generation
- **Priority:** P1 (owner feature for TTRPG use; blocked on the beta
  release)
- **Added:** 2026-12-05 (owner-directed: Confirm Build row becomes
  "Build: [Map] [3D Scene]").
- **Description:** "3D Scene" is the existing godot build flow
  unchanged. "Map" assembles a battlemap prompt deterministically from
  the user prompt + RESOLVED scene objects + light-source atmosphere
  phrases + fixed style suffix + a user "Map notes" field, sends it to
  the image backend (ComfyUI-direct adapter behind an ImageClient
  contract; Iguana Studio later), draws the 5-foot grid PROGRAMMATICALLY
  over the returned art (model-drawn grids are unreliable), and saves
  the PNG to the project folder (map/, timestamped) + shows it on
  Confirm.
- **Design/spec:** `docs/design-wb-039-battlemap-generation.md`,
  `docs/spec-wb-039-battlemap-generation.md`.
- **Cross-references:** WB-035 (drawio map + snapshot conventions),
  WB-036 (resolved scene = prompt material), user data root (artifact
  home), stack image services (ComfyUI / Iguana Studio port 7862).
- **Acceptance:** spec A-1/A-2 — offline assembly + overlay + client
  tests green; live: Wizard's Study battlemap PNG with correctly scaled
  5-ft grid; 3D Scene unchanged.
