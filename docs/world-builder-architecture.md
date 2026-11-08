# world-builder — architecture overview

**World Builder** (final brand name TBD; the docs use `world-builder` as the
placeholder repo and product name) is a set of
tools for generating Godot 4 VR scenes from text prompts and for editing those
scenes without requiring the user to work directly inside the Godot editor. The
beta goal is a single, end-to-end proof of concept: a text prompt describing a
small scene is converted by a local LLM into a JSON scene description, then a
Godot-based builder produces a Godot scene file that can be opened in the Godot
Engine 4 editor.

World Builder is a new component of the **Narrative Engine** umbrella and is
intended to feed content into the future VR game **The Spire**. It also runs as a
standalone creative tool.

## Relationship to other projects

World Builder sits alongside the existing Narrative Engine repos:

- `ai-stack` — World Builder is registered as an app in the `stack` registry and
  reuses the existing `ai-net` Podman network and `stack` start/stop/install
  orchestration.
- `narrative_engine` / Rhapsode — Rhapsode generates scene descriptions and feeds
  them to World Builder via shared session files or JSON payloads. This is the
  primary runtime integration path for The Spire.
- `npc_maker` — shares the same KoboldCPP backend and multi-repo orchestration
  patterns; no direct data flow is planned for the beta.
- `iguana_studio` — shares ComfyUI/texture-generation patterns; direct
  integration is future work.
- `The Spire VR runtime` — not part of this repo yet. The runtime will consume
  World Builder's `.pack` output. The exact `jp-parent`-level integration
  (streaming vs. file import, local LAN API vs. shared disk) is still TBD.

## 1. System overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  host OS (Bazzite/Fedora, NVIDIA GPU, podman, systemd --user)               │
│                                                                             │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  ai-stack orchestration                                             │    │
│  │  stack CLI  ·  ai-stack-backends.service                            │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
│           │                                                                  │
│           ▼                                                                  │
│  ┌─────────────────────┐   ┌─────────────────────┐   ┌─────────────────┐    │
│  │  KoboldCPP backend  │   │  World Builder      │   │  Rhapsode       │    │
│  │  (shared narrative  │◄──┤  API/container      │◄──┤ narrative_engine│    │
│  │   + world LLM)      │   │  :7865 (TBD)        │   │                 │    │
│  │       :5001         │   │                     │   │                 │    │
│  └─────────────────────┘   └──────────┬──────────┘   └─────────────────┘    │
│                                       │                                      │
│                                       ▼                                      │
│                          ┌─────────────────────┐                             │
│                          │  Host-side Godot 4  │                             │
│                          │  scene builder      │                             │
│                          │  (headless/editor)  │                             │
│                          └──────────┬──────────┘                             │
│                                       │                                      │
│                                       ▼                                      │
│                          ┌─────────────────────┐                             │
│                          │  Output scene files │                             │
│                          │  .tscn / .scn / .pack│                            │
│                          └─────────────────────┘                             │
│                                       │                                      │
│                                       ▼                                      │
│                          ┌─────────────────────┐                             │
│                          │  The Spire VR       │                             │
│                          │  runtime (future)   │                             │
│                          └─────────────────────┘                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

For the beta, the user-facing flow is:

1. User (or Rhapsode) sends a text prompt to World Builder.
2. World Builder asks the shared KoboldCPP backend to produce a JSON scene
   description.
3. World Builder requests custom 3D models from Meshy.ai when primitives are
   insufficient.
4. World Builder writes the JSON scene file to a watched folder.
5. The host-side Godot builder notices the new JSON and generates the scene.
6. World Builder exports `.tscn`, `.scn`, and `.pack` for viewing or runtime use.

## 2. Component map

| Component | Purpose | Key files (future) |
|---|---|---|
| World Builder API | FastAPI app that accepts prompts, drives the LLM, and coordinates the builder | `main.py` |
| Prompt builder | Builds the KoboldCPP prompt and grammar for scene JSON | `services/prompt_builder.py` |
| Scene JSON schema | Pydantic models for rooms, objects, lights, player spawn, etc. | `models/schema.py` |
| Meshy client | Calls the Meshy.ai developer API to generate custom 3D models | `services/meshy.py` |
| Asset library index | JSON manifest of reusable assets in `data/library/` | `data/library/manifest.json` |
| Godot builder | Host-side Godot 4 script/CLI that consumes JSON and emits scene files | `godot_builder/` |
| Project template | Minimal Godot project the builder opens before importing a scene | `templates/godot_project/` |
| Container launcher | `run-podman.sh` and `Containerfile` for the API service | `Containerfile`, `run-podman.sh` |
| Frontend | Web UI for standalone scene generation and status | `templates/index.html`, `static/js/app.js`, `static/css/style.css` (pending WB-017) |

> **Frontend framework decision pending (WB-017).** The rest of the umbrella has
> moved off the no-build vanilla-JS SPA pattern: AI Ecosystem (`ai-stack/stack-ui`)
> converted to **pytincture + wapyt** (Python-in-the-browser via Pyodide) on
> 2026-10-26, and Iguana Studio followed on 2026-10-27. Before implementing
> WB-009, decide whether World Builder adopts the `appcode/` + `service.py` +
> `ui/` layout (closest analog: `ai-stack/stack-ui/`) or remains a deliberate
> vanilla-JS exception. If adopting pytincture, two documented gotchas apply:
> plain routes (`/api/health`, `/upload`, `/outputs/...`) must be mounted *in
> front of* the pytincture app (it registers a catch-all route), and the browser
> packager only follows name-style imports (`from ui.common import spawn`),
> never module imports.

## 3. App registry / entry points

World Builder is expected to be registered in `ai-stack/stack` as the `worldbuilder`
app:

| Key | Label | Port | Kind | Health URL |
|---|---|---|---|---|
| `worldbuilder` | World Builder | 7865 (TBD) | container | `/api/health` |

The production entry point will be `run-podman.sh`:

```bash
./run-podman.sh              # build (first run) + start
./run-podman.sh --rebuild    # rebuild after code/template/static changes
./run-podman.sh --port 8865  # publish on a different host port
```

For local development with dependencies installed on the host:

```bash
python run.py                # uvicorn dev launcher with autoreload
```

### Environment variables (proposed)

| Var | Default (container) | Purpose |
|---|---|---|
| `KOBOLD_URL` | `http://koboldcpp:5001` | KoboldCPP endpoint |
| `GODOT_PROJECT` | `/app/godot_project` | Path to the template Godot project |
| `SCENE_INBOX` | `/app/scenes/inbox` | Folder the API writes JSON into |
| `SCENE_OUTBOX` | `/app/scenes/outbox` | Folder the builder writes scene files into |
| `MESHY_SETTINGS` | `/app/data/meshy.json` | Restricted settings file holding the Meshy API key |
| `MESHY_TIMEOUT` | `300` | Seconds to wait for a synchronous Meshy job |

## 4. Backend / service / runtime design

### 4.1 Text-to-JSON LLM

- **Reuses the existing KoboldCPP backend** (`koboldcpp:5001`) and the same GGUF
  model already used by Rhapsode. There is **no separate world-builder LLM
  container** for the beta.
- For the beta, the LLM produces a **single JSON payload** describing a small
  scene (e.g., one room).
- **Context budget discipline.** The shared backend now serves models that may
  emit reasoning tags (e.g., GLM-4.5/4.6 Air with NoThink fallback). The prompt
  builder should adopt the same budgeting used by Rhapsode/Companion:
  reserve context for continuation rounds (`muninn.context.reply_reserve(…,
  continue_rounds=3)` style) and fit the prompt to the context window before
  generation, then guard with `muninn.text.strip_reasoning` before GBNF/JSON
  parsing. On a 12 GB card the context window is tight enough that window-
  fitting is a correctness requirement, not politeness — an oversized prompt
  silently truncates the scene description off the front.
- The output is constrained with a **GBNF grammar** so the result is valid JSON
  and only contains supported scene object types. This mirrors the approach
  already used by Rhapsode's narrative engine.
- The prompt builder constructs a system prompt that instructs the model to:
  - Use Godot primitives (`CubeMesh`, `CylinderMesh`, `SphereMesh`, etc.) when
    possible.
  - Emit a hierarchical node tree matching the Godot scene tree.
  - Include lighting, camera, player spawn, navigation mesh hints, and
    collision shapes.
  - Request a custom Meshy model (with its own text prompt) when primitives are
    insufficient.
- Because the same KoboldCPP instance serves both narrative and world-builder
  requests, requests are serialized through a single queue. On the development
  host this is also a **VRAM constraint, not just a latency one**: a multi-room
  scene generation monopolizes the queue and the visible VRAM that Rhapsode and
  Companion need. Cap per-request `max_length` deliberately and keep beta scene
  sizes small. A dedicated world-builder LLM is **physically impossible on a
  single 12 GB card** (two models cannot be resident concurrently; per-request
  model swapping would thrash both queue and VRAM) — see WB-015 for the reworked
  evaluation framing.

### 4.2 Meshy.ai model generation

- The LLM decides whether each object should be a primitive or a custom model.
- When a custom model is needed, the LLM also produces a text prompt for Meshy.
- For the beta, Meshy is called **synchronously** during scene generation.
  Asynchronous job polling with status endpoints is future work.
- **Meshy keeps the asset pipeline off the local GPU entirely.** This is a
  feature on the 12 GB development host, not just a beta simplification: remote
  3D asset generation costs zero local VRAM, while any local image-model path
  (ComfyUI textures) competes with the loaded LLM for the same card. See §10
  and §12.
- Generated models are downloaded into the scene project's `assets/` folder.
  The Godot builder moves reusable models into `data/library/models/meshy/` and
  records them in `data/library/manifest.json`.
- The Meshy API key is read from a settings file (`MESHY_SETTINGS`) with
  restrictive permissions (0600). A production-ready key distribution model is
  still TBD.

### 4.3 Godot scene builder

- The builder runs **on the host/game system**, not inside the World Builder
  container, for the beta.
- It watches a folder (`SCENE_INBOX`) for new JSON scene files.
- When a new JSON arrives, it creates a Godot project from the template and
  generates the scene from the JSON description.
- It exports three outputs:
  - `.tscn` — editable Godot text scene
  - `.scn` — binary optimized scene
  - `.pack` / `.pck` — packed runtime scene, produced via Godot's
    `--export-pack` CLI preset
- The builder is pinned to **Godot 4.4-stable**.
- Scene construction is currently CPU-only, but GPU access may be needed later
  for procedural meshes or texture generation.

### 4.4 Scene and project file layout

Beta layout (one project per scene):

```
world-builder/
└── data/
    ├── scenes/
    │   └── <scene-id>/
    │       ├── project.godot
    │       ├── scene_001.tscn
    │       ├── scene_001.scn
    │       ├── scene_001.pack
    │       └── assets/
    │           └── (scene-local copies of library assets)
    └── library/
        ├── manifest.json
        ├── models/
        │   ├── meshy/
        │   └── primitives/
        ├── materials/
        ├── textures/
        └── audio/
```

Future layout (one project per story location, multiple scenes):

```
world-builder/
└── data/
    └── projects/
        └── tavern/
            ├── project.godot
            ├── common_room.tscn
            ├── kitchen.tscn
            └── assets/
```

The scene filename uses an ID such as `scene_001.tscn`; the scene tree root label
is human-readable (e.g., `"Tavern Common Room"`).

## 5. Common control flows

### 5.1 Standalone prompt to scene

1. User opens the World Builder web UI and types a prompt.
2. UI POSTs `/api/scenes` with the prompt.
3. API builds a grammar-constrained KoboldCPP request.
4. KoboldCPP returns JSON scene description.
5. API requests Meshy models synchronously and places downloads in the scene
   project's `assets/` folder.
6. API moves reusable assets into `data/library/` and updates
   `data/library/manifest.json`.
7. API writes the JSON to `SCENE_INBOX`.
8. Host Godot builder detects the file and generates the scene.
9. Builder writes `.tscn`, `.scn`, and `.pack` to `SCENE_OUTBOX`.
10. API reports completion with file paths/URLs.

### 5.2 Rhapsode-driven scene generation

1. Rhapsode produces scene prose as part of an arc.
2. Rhapsode writes a shared session/JSON payload containing the prose and a
   scene ID.
3. World Builder polls or is notified of the new request.
4. Steps 3–10 from the standalone flow run.
5. The resulting `.pack` is made available to The Spire VR runtime.

> **Rhapsode's contract is richer than "sends a text prompt" (WB-016).** Since
> the 2026-11-05 sync, Rhapsode tracks **scene presence** (who is in-scene,
> exits, "nobody when the player is alone"), a **quest ledger** narrated into
> the story, and **per-NPC state** (witnessed moments, per-NPC feelings,
> relationship milestones, restated physical limits) in
> `narrative_engine/models/schema.py`, `narrative_engine/services/scene.py`, and
> `narrative_engine/services/quests.py`. The bare prose handoff above should grow
> a **Rhapsode → World Builder scene-description adapter** that maps that
> structured state into WB scene JSON instead of relying on prompt text alone.
> A side benefit on the 12 GB host: presence-aware scene descriptions mean
> World Builder generates *only what is in-scene* — fewer objects per
> generation, smaller JSON bursts, less queue/VRAM pressure.

## 6. Security model

- **Single-user / no auth.** World Builder is a local creative tool like
  Rhapsode and Iguana Studio; it does not use accounts.
- **Same-origin enforcement on writes.** Following the pytincture baseline now
  used across the umbrella, mutating endpoints accept only `application/json`
  requests from the same origin (validate `Origin` / `Sec-Fetch-Site`); a
  cross-origin form cannot satisfy this. If the pytincture frontend is adopted
  (WB-017), its framework provides this guarantee for BFF writes automatically.
- **LAN-aware Host check instead of blanket trust.** World Builder still binds
  to all interfaces on its chosen port so a VR headset on the same LAN can
  reach it, but it should adopt the iguana_studio pattern (commit `1eb1f3b`):
  a Host check that admits the machine's own hostnames/LAN names and rejects
  unrecognized `Host` headers, rather than accepting anything that arrives.
  It is intended for trusted local networks.
- **Meshy API key protection.** The key is stored in a settings file with 0600
  permissions and read from `MESHY_SETTINGS`. A production distribution model
  for the key is still TBD.
- **The Spire VR runtime integration.** The runtime runs on the same local
  gaming PC and does not authenticate to World Builder. Initial integration is
  through shared files on disk; streaming or direct API communication is future
  work.

## 7. Container / runtime details

- The World Builder API/service runs in a Podman container on `ai-net`.
- The Godot builder runs on the host for the beta; containerization is a future
  deployment option.
- The container is expected to be based on `python:3.12-slim`.
- Bind mounts are planned for:
  - `world-builder/data/` → `/app/data/` (persistent scene and library state)
  - `world-builder/godot_builder/` → `/app/godot_builder/` (builder scripts)
  - `world-builder/templates/` → `/app/templates/` (Godot project template)
- `SCENE_INBOX` and `SCENE_OUTBOX` may be subdirectories of `/app/data/scenes/`
  or separate bind-mounted host paths, depending on how the host Godot builder
  is configured to watch for work.

## 8. Cross-cutting rules

- **Beta first.** Prove the prompt → JSON → Godot scene path before optimizing
  latency, streaming, or VRAM handoff.
- **One 12 GB card serves everything.** KoboldCPP, ComfyUI, and any GPU work
  share a single 12 GB card in development. Every design decision that touches
  the GPU must account for contention; anything that cannot fit alongside a
  loaded LLM is out of scope for dev (see §10 and §12).
- **Grammar-constrained JSON.** Use GBNF to keep the LLM output valid and
  bounded, matching Rhapsode's narrative-engine approach.
- **Strip reasoning before parsing.** Run output through a
  `muninn.text.strip_reasoning`-style guard before GBNF/JSON parsing; the
  shared backend may serve models that emit reasoning tags despite NoThink
  selection.
- **Primitive-first geometry.** Prefer Godot primitives; only call Meshy when
  the LLM decides primitives are insufficient.
- **Synchronous external calls in beta.** Meshy is called synchronously for
  simplicity; async job polling is future work.
- **Host-side builder in beta.** The Godot builder runs on the host to avoid
  containerizing Godot before the workflow is proven.
- **Version-pinned Godot.** The builder targets Godot 4.4-stable.
- **No secrets in repo.** Meshy API keys and any auth secrets are env-only or
  in a restricted file outside version control.
- **Shared asset library.** Reusable assets are stored in `data/library/` and
  tracked by `manifest.json` so multiple scenes can reference them.
- **Scene identity.** Filenames use IDs; scene tree labels are human-readable.

## 9. Data persistence

| Path | Holds |
|---|---|
| `data/scenes/<scene-id>/` | One Godot project per scene: `.tscn`, `.scn`, `.pack`, `project.godot`, `assets/` |
| `data/library/manifest.json` | Asset library index: IDs, paths, source, and usage metadata |
| `data/library/models/meshy/` | Downloaded Meshy models |
| `data/library/models/primitives/` | Reusable primitive assets if any |
| `data/library/materials/` | Shared materials |
| `data/library/textures/` | Shared textures |
| `data/library/audio/` | Shared audio |
| `SCENE_INBOX` | JSON files waiting for the Godot builder |
| `SCENE_OUTBOX` | Generated `.tscn`, `.scn`, and `.pack` files |
| `templates/godot_project/` | Base Godot project used by the builder |

## 10. Resource budget / gotchas

- **Development target is a single 12 GB NVIDIA GPU** with roughly 9 GB of
  usable VRAM for LLMs. This is the *only* verified host profile: every claim
  in this doc is "verified on 12 GB." (Umbrella host-profile work such as
  ai-stack's `stack route` / HALO_PLAN describes deployment appliances that do
  not exist in the development environment; World Builder's code should read
  GPU/back-end configuration from the environment rather than hardcode 12 GB,
  so the same checkout runs correctly if a larger host ever appears — but no
  beta assumption may depend on one.)
- **World Builder is a burst consumer on a shared card.** It shares the same
  KoboldCPP backend as Rhapsode and Companion, so requests are serialized
  through a single queue — and on 12 GB that queue is a *VRAM* constraint, not
  just a latency one: a multi-room scene monopolizes visible VRAM the other
  frontends need. Cap per-request `max_length`; keep beta scenes small.
- Beta turnaround time may be slow; optimization is explicitly out of scope for
  the first proof of concept.
- Meshy.ai is a remote paid API; synchronous calls add network latency and
  cost. On the plus side it costs **zero local VRAM** — keep 3D asset
  generation remote for as long as possible.
- Godot 4 scene files can reference external resources by relative path; moving
  output files after generation may break those references.
- **Texture generation rules (if/when ComfyUI is used, see §12):**
  - Only SD 1.5-class checkpoints are known to coexist with a loaded LLM on
    12 GB; SDXL alongside a loaded LLM OOMs, and WAN-scale video needs the
    card exclusively.
  - Smaller-step-count turbo models (e.g., Iguana Studio's Z-Image Turbo) are
    plausible quality upgrades but are **untested on 12 GB alongside a loaded
    LLM** — step count does not guarantee smaller VRAM residency.
  - ComfyUI holds VRAM after a job: every texture run must be followed by
    `POST /free` (`unload_models: true, free_memory: true`) before scene
    generation resumes, or the next KoboldCPP request OOMs.
  - FLUX.2/WAN-class generation is out of scope on 12 GB; it belongs to larger
    deployment hosts only.
  - A legitimate alternative is to defer textures entirely for beta: Meshy
    already covers 3D assets off-GPU.
- **The card is deliberately emptied sometimes (WB-020).** The user manually
  arbitrates the shared GPU between AI work and desktop GPU loads (games,
  Blender) via the `stack` CLI (`./stack stop koboldcpp` / `./stack down all`
  before, `./stack up` after). Start-at-boot/linger is declined by design, so
  World Builder must treat "backend unreachable" as a normal, first-class
  state: clear offline messaging, resumable failures, and **no code path that
  ever starts or restarts a backend** — arbitration belongs to the user.

## 11. Brittle seams

| Seam | Location | Why it exists | Mitigation |
|---|---|---|---|
| Shared KoboldCPP queue | `services/kobold.py` / `ai-stack/koboldcpp` | World Builder reuses the same model/backend as Rhapsode | Document request queuing; on 12 GB a dedicated LLM is impossible — manage via request caps and scene-size limits (WB-015) |
| Shared 12 GB VRAM | KoboldCPP ↔ ComfyUI ↔ builder | One card serves text, image, and future texture work | `/free` after every ComfyUI job; SD 1.5-class models only while an LLM is loaded |
| Synchronous Meshy calls | `services/meshy.py` | Chosen for beta simplicity; also keeps asset generation off the local GPU | Add async job polling and status endpoints later |
| Meshy API key distribution | `MESHY_SETTINGS` file | No production distribution model yet | Restrict file permissions; design production key model later |
| Host-side Godot builder | `godot_builder/` | Avoids containerizing Godot before workflow is proven | Document host Godot 4.4 dependency; plan container path later |
| JSON → Godot mapping | prompt grammar + builder | Godot node names and JSON field names must stay in sync | Version the JSON schema and test round-trips |
| Output path references | `.tscn` / `.pack` | Godot resources reference paths | Keep generated assets and scenes in stable relative locations |
| Asset manifest vs database | `data/library/manifest.json` | Simple JSON index for beta | Migrate to a real database if the library grows large |
| Reasoning-tag leakage | KoboldCPP → GBNF parser | Shared backend may serve reasoning models (GLM-4.5/4.6 Air) | Strip reasoning tags before JSON parsing (`muninn.text.strip_reasoning`) |

## 12. Extension points

| Want to add… | Touch… |
|---|---|
| A new object primitive | Update GBNF grammar and Godot builder mapping |
| A new asset source | Add a client module (e.g., ComfyUI textures, Sketchfab) |
| Streaming scene generation | Split LLM output into chunked objects and SSE to frontend |
| Async Meshy jobs | Add job store + polling endpoints |
| Containerized Godot builder | Add `Containerfile` and orchestration in `run-podman.sh` |
| Editor toolset | Add frontend panels and Godot PACK re-import |
| VR runtime integration | Define `.pack` consumption contract with The Spire |
| Procedural textures | Integrate ComfyUI or another image backend — SD 1.5-class only while an LLM is loaded on 12 GB, mandatory `POST /free` after each job; FLUX.2/WAN-class is out of scope in dev |
| Dedicated world-builder LLM | Not feasible on a single 12 GB card (no concurrent model residency); re-evaluate only as a smaller/quantized scene-specialized GGUF in the *same* slot, or on a larger deployment host (WB-015) |
| Multi-scene story projects | Extend project template to hold multiple `.tscn` files |

## 13. Related docs

- `docs/stack-architecture.md` — umbrella-level map
- `docs/ai-stack_architecture.md` — orchestration layer and app registry
- `docs/narrative_engine_architecture.md` — Rhapsode and narrative engine
- `docs/cross-repo-patterns.md` — reusable stack patterns
- `docs/cross-repo-interaction-index.md` — cross-repo file index
- `docs/task_status_world-builder.md` — implementation task tracking

## 14. Files usually needed for detailed work

| Topic | Files to add to the chat |
|---|---|
| App registry | `ai-stack/stack` |
| KoboldCPP backend | `ai-stack/koboldcpp/Containerfile`, `ai-stack/koboldcpp/start.sh` |
| Narrative engine JSON/grammar patterns | `narrative_engine/rhapsode/grammar.py`, `narrative_engine/rhapsode/models.py` |
| Rhapsode scene-state contract (WB-016 adapter) | `narrative_engine/models/schema.py`, `narrative_engine/services/scene.py`, `narrative_engine/services/quests.py` |
| Kobold client context budgeting / reasoning strip | `narrative_engine/services/kobold.py`, `npc_maker/services/kobold.py` (muninn utilities: `reply_reserve`, `strip_reasoning`) |
| Eval harness pattern | `narrative_engine/eval/story_memory/run.py`, `npc_maker/eval/companion_memory/run.py` |
| Container patterns | `npc_maker/Containerfile`, `npc_maker/run-podman.sh` |
| Frontend SPA patterns (legacy) | `npc_maker/templates/index.html`, `npc_maker/static/js/app.js` |
| pytincture + wapyt patterns (if adopted per WB-017) | `ai-stack/stack-ui/appcode/`, `ai-stack/stack-ui/service.py`, `ai-stack/stack-ui/CLAUDE.md` |
| ComfyUI free/unload endpoint | `ai-stack/comfyui/`, `iguana_studio/comfyui-auto/client.py` |
