# WORLD-BUILDER task status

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

## Open tasks

| ID | Task | Priority | Depends on | Blocks |
|---|---|---|---|---|
| WB-002 | Design editor toolset for non-Godot users | P3 | WB-001 | — |
| WB-006 | Document OpenSim reference findings | P3 | WB-001 | WB-002 |
| WB-007 | Create `world-builder` repository skeleton | P1 | WB-DISC-001 | WB-008 |
| WB-008 | Implement text-to-JSON prompt builder and GBNF grammar | P1 | WB-003, WB-004, WB-007 | WB-009 |
| WB-009 | Implement FastAPI service and standalone SPA | P1 | WB-005, WB-008 | WB-010, WB-012 |
| WB-010 | Implement host-side Godot builder and project template | P1 | WB-004, WB-009 | WB-011 |
| WB-011 | Integrate Meshy.ai synchronous model generation | P2 | WB-004, WB-010 | — |
| WB-012 | Register World Builder in `ai-stack/stack` | P2 | WB-009 | — |
| WB-013 | Create `docs/world-builder-architecture.md` | P1 | WB-DISC-001 | — |
| WB-014 | Create `docs/task_status_world-builder.md` | P1 | WB-DISC-001 | — |
| WB-015 | Evaluate dedicated world-builder LLM | P5 | WB-009 | — |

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
- **Cross-references:** Depends on WB-003, WB-004, WB-007. Blocks WB-009.
- **Acceptance:** A sample prompt can be sent to KoboldCPP and produce valid
  scene JSON.
- **Bootstrap approach:** Reuse the existing KoboldCPP native-client pattern
  from `ai-story-maker/rhapsode/llm.py` (grammar + seed + generation recording)
  and the GBNF construction patterns from
  `ai-story-maker/rhapsode/grammar.py`. Adapt Pydantic model conventions from
  `ai-story-maker/rhapsode/models.py` for scene/room/object/lighting schemas.

### WB-009 — Implement FastAPI service and standalone SPA
- **Priority:** P1
- **Description:** Build the FastAPI app with `/api/scenes` and health endpoints,
  plus a vanilla-JS SPA for submitting prompts and viewing status.
- **Cross-references:** Depends on WB-005, WB-008. Blocks WB-010, WB-012.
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
- **Description:** After the beta is working, evaluate whether scene-generation
  throughput or quality would benefit from a dedicated KoboldCPP instance with
  a model specialized for structured JSON/scene output.
- **Cross-references:** Depends on WB-009.
- **Acceptance:** A decision note exists recommending whether to keep the
  shared LLM or add a dedicated backend.
