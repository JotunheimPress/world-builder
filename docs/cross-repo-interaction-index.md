# Cross-repo interaction index

Quick reference for finding code that touches shared concerns across the
Narrative Engine umbrella. Add this file to a chat session first when a question
spans multiple repos; it points to the specific files that should be added next.

The umbrella currently contains:

- `ai-stack` — shared orchestration, backends (KoboldCPP, ComfyUI), and AI Ecosystem dashboard
- `ai-story-maker` — Rhapsode story/RPG/chat engine
- `companion` — Pantheon Companion character-card chat + desktop avatar
- `iguana_studio` — ComfyUI prompt GUI / animation tools
- `pantheon` — public landing repo and bootstrap installer
- `world-builder` — text-to-Godot-4 VR scene generation (beta design)

## Bootstrap installer / reference snapshots

| Repo | File | Role | Add when asking… |
|---|---|---|---|
| pantheon | `install.conf` | JSON manifest: ai-stack/frontend repos, branches, default model | How the installer knows what to clone |
| pantheon | `refs/stack` | Reference snapshot of `ai-stack/stack` | How the orchestrator is seeded before ai-stack manages itself |
| pantheon | `refs/ai-stack-backends.service` | Reference snapshot of systemd unit | How backend auto-start is seeded |
| pantheon | `refs/koboldcpp/Containerfile` | Reference snapshot of KoboldCPP image build | How the KoboldCPP backend is seeded |
| pantheon | `refs/koboldcpp/start.sh` | Reference snapshot of KoboldCPP runtime launch | How KoboldCPP start logic is seeded |
| pantheon | `refs/stack-ui/provenance.py` | Reference snapshot of download provenance service | How the dashboard provenance service is seeded |
| pantheon | `refs/stack-ui/run-podman.sh` | Reference snapshot of dashboard container launcher | How the dashboard launcher is seeded |
| pantheon | `refs/user_guide/*.html`, `refs/user_guide/css/style.css` | Static HTML user guide | How onboarding docs are shipped |

## Default model source

| Repo | File | Role | Add when asking… |
|---|---|---|---|
| pantheon | `install.conf` | Declares default GGUF filename, URL, size, sha256 | Where the default LLM model comes from |
| ai-stack | `stack-ui/services/provenance.py` | Records model download origin metadata | How download provenance is stored |
| ai-stack | `stack-ui/services/downloads.py` | Performs actual model downloads | How models are fetched |

## KoboldCPP text generation

| Repo | File | Role | Add when asking… |
|---|---|---|---|
| ai-stack | `koboldcpp/Containerfile` | Backend image build | How KoboldCPP is containerized |
| ai-stack | `koboldcpp/start.sh` | Runtime launch, model env, ChatML adapter | How the backend starts and loads models |
| ai-stack | `ai-stack-backends.service` | systemd unit template | How `stack on/off` works |
| ai-stack | `stack` | CLI registry, start/stop/install | How frontends discover and start the backend |
| pantheon | `refs/koboldcpp/Containerfile` | Bootstrap snapshot of KoboldCPP image build | How the installer seeds the backend |
| pantheon | `refs/koboldcpp/start.sh` | Bootstrap snapshot of KoboldCPP runtime launch | How the installer seeds backend launch |
| ai-story-maker | `services/kobold.py` | Streaming chat client over `/v1/chat/completions` | How prose is streamed to a frontend |
| ai-story-maker | `rhapsode/llm.py` | Native `/api/v1/generate` client with grammar + seed | How structured JSON/quest generation works |
| ai-story-maker | `services/prompt_builder.py` | Mode-specific prompt construction | How story/RPG/chat prompts are built |
| ai-story-maker | `rhapsode/llm.py` | Generation recording (prompt, params, seed, grammar hash, latency) | How every LLM call is logged for tuning |
| companion | `services/kobold.py` | Streaming chat + auto-continue + think stripping | How the companion streams replies |
| companion | `services/prompt_builder.py` | Character/persona/relationship/memory prompt injection | How companion prompts are built |
| world-builder | `engine/prompt_builder.py` (future) | GBNF scene-JSON prompt construction | How text prompts become Godot scene JSON |
| world-builder | `engine/llm.py` (future) | Native `/api/v1/generate` with grammar for scene JSON | How the scene LLM request is made |

## ComfyUI image generation

| Repo | File | Role | Add when asking… |
|---|---|---|---|
| ai-stack | `comfyui/Containerfile` | Backend image build | How ComfyUI is containerized |
| ai-stack | `comfyui/start.sh` | Runtime launch | How the backend starts |
| ai-stack | `stack` | CLI registry, start/stop/install | How frontends discover and start the backend |
| ai-story-maker | `services/comfyui.py` | Workflow builder, prompt polling, image fetch | How a frontend generates images |
| ai-story-maker | `services/prompt_builder.py` | `build_image_prompt()` helper | How image prompts are composed from context |
| companion | `services/comfyui.py` | img2img sprite workflows + SD 1.5/SDXL/FLUX dispatch | How expression sprites are generated |
| companion | `services/expressions.py` | Emotion classification + sprite orchestration | How mood maps to sprites |
| iguana_studio | `comfyui-auto/server.py` | FastAPI routes, job tracking, gallery | How the GUI drives ComfyUI |
| iguana_studio | `comfyui-auto/client.py` | Queue, websocket progress, poll `/history`, download | How the GUI talks to ComfyUI |
| iguana_studio | `comfyui-auto/workflows/text2img.py` | Text → image workflow | How Iguana builds base image graphs |
| iguana_studio | `comfyui-auto/workflows/img2img.py` | Image → image workflow | How Iguana builds img2img graphs |
| iguana_studio | `comfyui-auto/workflows/flux.py` | FLUX.1 workflow builder | How FLUX checkpoints are handled |
| iguana_studio | `comfyui-auto/workflows/photomaker.py` | PhotoMaker V2 graph | How identity portraits are built |
| iguana_studio | `comfyui-auto/workflows/kontext.py` | Flux Kontext instruction editing | How instruction-driven edits work |
| iguana_studio | `comfyui-auto/workflows/video.py` | WAN 2.2 text/image → video | How video generation works |
| iguana_studio | `comfyui-auto/workflows/lora.py` | LoRA chain injection | How LoRAs are spliced into graphs |
| iguana_studio | `comfyui-auto/workflows/defaults.py` | `is_flux()` / `is_sdxl()` / `base_of()` | How checkpoint type is detected |
| world-builder | `engine/comfyui.py` (future) | Texture-generation workflow integration | How World Builder may generate scene textures |

## World Builder scene generation

| Repo | File | Role | Add when asking… |
|---|---|---|---|
| ai-stack | `stack` | App registry (`worldbuilder` entry) | How World Builder is started/stopped |
| ai-story-maker | `rhapsode/*.py` | Narrative engine scene prose | How Rhapsode produces scene descriptions |
| ai-story-maker | `services/kobold.py` | Streaming prose generation | How scene descriptions are written |
| world-builder | `service.py` + `engine/scene_pipeline.py` (future) | FastAPI app and scene orchestration | How prompts are accepted and tracked |
| world-builder | `engine/prompt_builder.py` (future) | GBNF scene-JSON prompt construction | How text prompts become Godot scene JSON |
| world-builder | `engine/meshy.py` (future) | Meshy.ai 3D model client | How custom objects are generated |
| world-builder | `godot_builder/` (future) | Host-side Godot 4 builder scripts | How JSON becomes `.tscn`/`.scn`/`.pack` |
| world-builder | `templates/godot_project/` (future) | Base Godot project template | How the builder initializes a project |
| world-builder | `data/library/manifest.json` (future) | Reusable asset index | How scene assets are tracked |

## Backend capability / inventory proxying

| Repo | File | Role | Add when asking… |
|---|---|---|---|
| iguana_studio | `comfyui-auto/server.py` (`/checkpoints`, `/loras`) | Proxy ComfyUI `object_info` to populate pickers | How to list installed checkpoints/LoRAs from ComfyUI |
| ai-stack | `stack-ui/services/inventory.py` | Safe target selection by collection key | How the dashboard picks model download destinations |
| ai-stack | `stack-ui/services/nodes.py` | Parse `CUSTOM_NODES` from `stack` | How the dashboard lists pinned custom nodes |

## File serving with path traversal protection

| Repo | File | Role | Add when asking… |
|---|---|---|---|
| iguana_studio | `comfyui-auto/server.py` (`/outputs/{filename}`, `DELETE /outputs/{filename}`) | Serve/delete generated media with basename guard + suffix allowlist | How to safely expose user-generated files |
| ai-stack | `stack-ui/services/downloads.py`, `inventory.py` | Basename validation, collection-key destinations | How to validate paths server-side |
| world-builder | `service.py` (future) | Serve generated `.tscn`/`.pack` and asset downloads | How scene output files are exposed |

## Static documentation / user guide

| Repo | File | Role | Add when asking… |
|---|---|---|---|
| pantheon | `refs/user_guide/index.html` | Welcome page and guide entry point | How the guide introduces the stack |
| pantheon | `refs/user_guide/nav.html` | Canonical sidebar navigation block | What the guide's nav structure is |
| pantheon | `refs/user_guide/toc.html` | Redirect page to `index.html` | How the guide root is handled |
| pantheon | `refs/user_guide/css/style.css` | Shared CSS, light/dark mode, callout styles | How the guide is styled |
| pantheon | `refs/user_guide/prerequisites.html` | Hardware, OS, driver, Podman, CDI, Bazzite notes | How to prepare the host |
| pantheon | `refs/user_guide/installation.html` | Clone ai-stack, run installer, clone frontends, start backends | How to install the stack |
| pantheon | `refs/user_guide/first-login.html` | Initial ADMIN password, change password, add users | How to log in for the first time |
| pantheon | `refs/user_guide/backends.html` | KoboldCPP/ComfyUI overview, `ai-net`, health checks | How the shared backends work |
| pantheon | `refs/user_guide/koboldcpp-models.html` | GGUF models, `model.env`, GPU layers, ChatML adapter | How to set up the LLM backend |
| pantheon | `refs/user_guide/comfyui-models.html` | Checkpoints, SD 1.5/SDXL/FLUX/video, model paths | How to set up the image backend |
| pantheon | `refs/user_guide/stack-commands.html` | Full `stack` CLI reference | What commands are available |
| pantheon | `refs/user_guide/ai-ecosystem.html` | Dashboard usage, model downloads, VRAM planner | How to use the web dashboard |
| pantheon | `refs/user_guide/companion.html` | Pantheon Companion features and workflow | How to use the chat frontend |
| pantheon | `refs/user_guide/rhapsode.html` | Rhapsode story engine concepts and workflow | How to use the story frontend |
| pantheon | `refs/user_guide/iguana-studio.html` | Iguana Studio modes and CLI | How to use the image frontend |
| pantheon | `refs/user_guide/world-builder.html` (future) | World Builder scene generation workflow | How to use the VR scene frontend |
| pantheon | `refs/user_guide/vram-and-gaming.html` | VRAM sharing, freeing VRAM, gaming workflow | How to manage GPU memory |
| pantheon | `refs/user_guide/updating.html` | Update ai-stack, frontends, backends, custom nodes | How to update the stack |
| pantheon | `refs/user_guide/troubleshooting.html` | Diagnostics, common failures, fixes | How to fix problems |
| pantheon | `refs/user_guide/reference.html` | Ports, paths, commands, env vars, glossary | Quick lookup |

## Container / network / runtime patterns

| Pattern | Repo | File | What it demonstrates |
|---|---|---|---|
| Backend container on `ai-net` | ai-stack | `koboldcpp/Containerfile`, `comfyui/Containerfile` | Base images, CDI GPU access, healthchecks |
| Frontend container on `ai-net` | ai-story-maker | `Containerfile`, `run-podman.sh` | How a frontend joins the shared network |
| Frontend container on `ai-net` | companion | `Containerfile`, `run-podman.sh` | Pantheon's container runtime |
| Frontend container on `ai-net` | iguana_studio | `comfyui-auto/Containerfile`, `comfyui-auto/run-podman.sh` | Iguana Studio's container runtime |
| Frontend container on `ai-net` | world-builder | `Containerfile` (future), `run-podman.sh` (future) | World Builder's container runtime |
| Fallback to host networking | ai-story-maker | `run-podman.sh` | What to do when `ai-net` is missing |
| Fallback to host networking | companion | `run-podman.sh` | What to do when `ai-net` is missing |
| Reaching host loopback from container | ai-story-maker | `run-podman.sh` (sets `KOBOLD_URL`), `services/comfyui.py` | `host.containers.internal` for ComfyUI |
| Reaching host loopback from container | companion | `services/comfyui.py`, `run-podman.sh` | `host.containers.internal:8188` for ComfyUI |
| Reaching ComfyUI by container DNS | iguana_studio | `comfyui-auto/run-podman.sh`, `comfyui-auto/server.py` | `comfyui:8188` on `ai-net` |
| Control-plane container driving host podman | ai-stack | `stack-ui/Containerfile`, `run-podman.sh` | Podman-remote-static client, socket dir mount, `--network=host` |
| Runtime HOME/XDG for `keep-id` | ai-stack | `stack-ui/entrypoint.sh` | Creating dirs owned by the runtime uid |
| systemctl shim over D-Bus | ai-stack | `stack-ui/shim/systemctl` | Reaching host systemd from a container |
| Podman client version pinning | ai-stack | `stack-ui/Containerfile` | Avoid client/server API skew |
| systemd user unit template | ai-stack | `ai-stack-backends.service` | How to run `stack up/down` from systemd |
| Bootstrap reference snapshots | pantheon | `refs/stack`, `refs/ai-stack-backends.service`, `refs/koboldcpp/*`, `refs/stack-ui/*` | Golden copies used to seed ai-stack before it can self-manage |
| Static HTML user guide | pantheon | `refs/user_guide/*.html`, `refs/user_guide/css/style.css` | Hand-edited, no-build onboarding docs |
| Dev launcher on host | ai-story-maker | `run.py` | uvicorn hot-reload for development |
| Dev launcher on host | companion | `run.py` | uvicorn dev launcher |
| Dev launcher + CLI on host | iguana_studio | `comfyui-auto/run.py` | CLI text2img/img2img/video |
| Dev launcher on host | world-builder | `run.py` (future) | uvicorn dev launcher |
| Podman Compose alternative | ai-story-maker | `compose.yaml` | Equivalent to `run-podman.sh` |
| Podman Compose alternative | companion | `compose.yaml` | Equivalent to `run-podman.sh` |
| TZ derivation from host | companion | `run-podman.sh` | Avoid UTC-only local time |
| Baked ONNX ML models | companion | `Containerfile` | Kokoro, whisper, rembg, BGE-small in image |
| No ML models baked in frontend | iguana_studio | `comfyui-auto/Containerfile` | Reuse shared ComfyUI model tree |
| Host-side tool outside container | world-builder | `godot_builder/` (future) | Godot builder runs on host while API runs in container |

## Data persistence patterns

| Pattern | Repo | File | What it demonstrates |
|---|---|---|---|
| JSON file per entity | ai-story-maker | `main.py` (sessions/scenarios/characters routes), `models/schema.py` | Plain JSON state, no database |
| JSON file per entity | companion | `main.py`, `models/schema.py` | Plain JSON state, per-user isolated |
| SQLite for high-volume records | ai-story-maker | `rhapsode/store.py` | Arcs, quests, ledger, generations |
| Host volume mounts with `:z` | ai-story-maker | `run-podman.sh`, `compose.yaml` | SELinux-safe persistent storage |
| Host volume mounts with `:z` | companion | `run-podman.sh`, `compose.yaml` | Whole `data/` bind mount |
| Host volume mounts with `:z` | iguana_studio | `comfyui-auto/run-podman.sh` | `outputs/` + `temp/` mounts |
| Host volume mounts with `:z` | world-builder | `run-podman.sh` (future) | `data/` + `templates/` + `godot_builder/` mounts |
| Bind-mounted model directories | ai-stack | `koboldcpp/start.sh`, `comfyui/start.sh` | Models live on host, containers mount them |
| Atomic file writes | ai-stack | `stack-ui/services/*.py` | Write `.tmp` then rename |
| Download provenance | ai-stack | `stack-ui/services/provenance.py` | `model-sources.json` at ecosystem root |
| Per-user isolated libraries | companion | `main.py` (`Ctx`), `models/schema.py` | `data/u/<uid>/...` |
| Per-(entity, persona) state files | companion | `services/relationship.py`, `services/memory.py` | `{cid}__{pid}.json` convention |
| In-memory job store | iguana_studio | `comfyui-auto/server.py` | Jobs live for process lifetime only |
| Asset library manifest | world-builder | `data/library/manifest.json` (future) | Reusable scene asset index |

## Model / download / inventory patterns

| Pattern | Repo | File | What it demonstrates |
|---|---|---|---|
| Provenance recording | ai-stack | `stack-ui/services/provenance.py` | Record where each downloaded file came from |
| Safe target selection | ai-stack | `stack-ui/services/inventory.py` | Choose destination by collection key, not full path |
| VRAM planning | ai-stack | `stack-ui/services/vram.py` | Estimate layer fit for GGUF + checkpoint |
| Model search/download | ai-stack | `stack-ui/services/hub.py`, `civitai.py`, `downloads.py` | HF/Civitai download threads |
| Custom node sync | ai-stack | `stack-ui/services/nodes.py` | Clone/pin ComfyUI custom nodes |
| Advisory fit bands | ai-stack | `stack-ui/services/hub.py` | `fits` / `tight` / `partial` / `unknown` |
| Single-slot download worker | ai-stack | `stack-ui/services/downloads.py` | Refuse second download, resume `.part`, cancel keeps stub |
| GGUF header parsing | ai-stack | `stack-ui/services/vram.py` | Read `block_count` and `general.architecture` |
| Filename-based model type | iguana_studio | `comfyui-auto/workflows/defaults.py` | Detect FLUX/SDXL/SD 1.5 from checkpoint name |
| External 3D model API | world-builder | `engine/meshy.py` (future) | Synchronous Meshy.ai custom model generation |

## App registry / orchestration

| Concern | Repo | File | What it demonstrates |
|---|---|---|---|
| Canonical app list | ai-stack | `stack` (top `reg()` table) | How frontends/backends are registered |
| Start/stop verbs | ai-stack | `stack` | `stack up`, `stack ai-story-maker`, `stack on/off` |
| Boot switch | ai-stack | `stack`, `ai-stack-backends.service` | User systemd on/off |
| Health checks | ai-stack | `stack`, backend `Containerfile`s | How status is determined |
| Allowlisted dashboard verbs | ai-stack | `stack-ui/services/stackctl.py` | What the UI can run |
| Single-slot action worker | ai-stack | `stack-ui/services/jobs.py` | Refuse second action, stream over SSE |
| Live target validation | ai-stack | `stack-ui/services/stackctl.py` | Targets come from `stack status`, not the request |
| New app registration example | ai-stack | `stack` | `worldbuilder` entry (future) |

## Narrative-engine-specific patterns

| Concern | Repo | File | What it demonstrates |
|---|---|---|---|
| Beat table / verb budget | ai-story-maker | `rhapsode/beats.py` | Deterministic story-circle progression |
| Grammar generation | ai-story-maker | `rhapsode/grammar.py` | GBNF from beat verbs + scoped catalog |
| Catalog scoping | ai-story-maker | `rhapsode/scoping.py` | Narrow 400-entry catalog to 10–30 IDs |
| World generation from prose | ai-story-maker | `rhapsode/worldgen.py` | Invent locations/factions/creatures/items |
| Scenario → engine adapters | ai-story-maker | `rhapsode/adapters.py` | One-way coupling between app and engine |
| Template fallback | ai-story-maker | `rhapsode/fallbacks/templates.py` | Never-stall quest generation |
| Versioned prompts | ai-story-maker | `rhapsode/prompts/*.md` | Reproducible prompt tuning |
| FastAPI router with injected deps | ai-story-maker | `rhapsode/api.py`, `main.py` | Decouple engine from host app schema |
| Deterministic unit tests for LLM-driven engine | ai-story-maker | `rhapsode/tests/test_*.py`, `rhapsode/harness/*.py` | Separate invariants from model quality |
| Scene prose → World Builder | ai-story-maker | `rhapsode/api.py` (future integration) | Export scene descriptions for VR generation |

## Relationship / emotion / memory patterns

| Concern | Repo | File | What it demonstrates |
|---|---|---|---|
| Multi-axis relationship model | ai-story-maker | `models/schema.py` (`Relationship`, `RelationshipPreset`) | Schema for evolving NPC relationships |
| Relationship evolution | ai-story-maker | `services/relationship.py` | Apply emotion valence to axes, stages, milestones |
| Emotion classification | ai-story-maker | `services/emotions.py` | Classify text into a label + valence |
| Rolling memory summarizer | ai-story-maker | `services/memory.py` | Fold older turns into a summary |
| Relationship prompt injection | ai-story-maker | `services/prompt_builder.py` | Add relationship descriptor to system prompt |
| Memory prompt injection | ai-story-maker | `services/prompt_builder.py` | Add rolling summary to system prompt |
| Source relationship system | companion | `services/relationship.py`, `RELATIONSHIP.md` | Original multi-axis implementation |
| Source memory system | companion | `services/memory.py`, `MEMORY.md` | Session summary + long-term + recall + auto-facts |
| Emotion/sprite mapping | companion | `services/expressions.py` | Classify + select sprite from card's set |
| Cross-session memory scope | companion | `services/memory.py` | Per (character × persona) `CharacterMemory` |
| Semantic recall | companion | `services/embeddings.py` | BGE-small CPU embeddings, margin gate |
| CLS-token embeddings / L2 norm | companion | `services/embeddings.py` | Pool position 0, normalize for cosine dot-product |

## Character card I/O

| Concern | Repo | File | What it demonstrates |
|---|---|---|---|
| V2/V3 PNG metadata import/export | companion | `services/card_io.py` | `chara`/`ccv3` tEXt chunks + JSON fallback |
| Sprite storage on card | companion | `models/schema.py`, `services/expressions.py` | Base64 expressions embedded in `CharacterCard` |

## Frontend / UI patterns

| Concern | Repo | File | What it demonstrates |
|---|---|---|---|
| Vanilla JS SPA | ai-story-maker | `templates/index.html`, `static/js/app.js`, `static/css/style.css` | No-build frontend consuming FastAPI |
| Vanilla JS SPA | companion | `templates/index.html`, `static/js/app.js`, `static/css/style.css` | No-build character-card frontend |
| Vanilla JS SPA | iguana_studio | `comfyui-auto/static/index.html` | No-build ComfyUI GUI |
| Vanilla JS SPA | ~~world-builder~~ | (superseded — WB-017 decision #35: pytincture + wapyt `appcode/` frontend) | was: no-build scene-generation frontend |
| FastAPI router mounting | ai-story-maker | `main.py`, `rhapsode/api.py` | Engine router injected into main app |
| Relationship strip UI | ai-story-maker | `static/js/app.js`, `services/relationship.py` | Per-NPC live relationship bars |
| Relationship strip UI | companion | `static/js/app.js`, `services/relationship.py` | Per-character live relationship bars |
| Mood meter UI | companion | `static/js/app.js`, `static/css/style.css` | Bipolar valence bar + mood label |
| Dashboard control plane | ai-stack | `stack-ui/server.py`, `stack-ui/static/js/app.js` | Controlling stack from browser |
| Dashboard security guards | ai-stack | `stack-ui/server.py` | Loopback binding + Host/Origin guards |
| SSE streaming from FastAPI | ai-story-maker | `services/kobold.py`, `static/js/app.js` | Token-by-token text display |
| SSE streaming from FastAPI | companion | `services/kobold.py`, `static/js/app.js` | Token-by-token chat display |
| SSE for long-running actions | ai-stack | `stack-ui/server.py`, `stack-ui/static/js/app.js` | Follow `stack up/down/restart` output |
| Modal-based UI (no routing) | companion | `templates/index.html`, `static/js/app.js` | Character/persona/preset/memory/voice modals |
| Expression preview + gallery | companion | `static/js/app.js`, `static/css/style.css` | Sprite preview at in-chat size, per-emo regen/delete |
| Memory modal tabs | companion | `static/js/app.js`, `templates/index.html` | Session vs long-term memory UI |
| Push-to-talk mic button | companion | `static/js/app.js` | Pointer-down/up MediaRecorder |
| Hands-free VAD + wake word | companion | `static/js/app.js` | Browser RMS gate + transcript prefix match |
| TTS quote handling (roleplay vs assistant) | companion | `static/js/app.js` | Speak quoted dialogue only, or whole reply |
| Barge-in / half-duplex audio | companion | `static/js/app.js`, `services/tts.py` | Stop TTS + abort generation |
| Virtualised gallery grid | iguana_studio | `comfyui-auto/static/index.html` | Only visible rows rendered |
| Floating `⋯` item menu | iguana_studio | `comfyui-auto/static/index.html` | One shared menu anchored to body |
| Live progress bar + ETA | iguana_studio | `comfyui-auto/static/index.html`, `comfyui-auto/client.py` | Websocket progress surfaced in UI |
| Async-populated checkpoint picker | iguana_studio | `comfyui-auto/static/index.html` | Sticky saved state after fetch |

## Authentication / security patterns

| Concern | Repo | File | What it demonstrates |
|---|---|---|---|
| Loopback-only dashboard | ai-stack | `stack-ui/server.py` | `127.0.0.1` binding + Host/Origin guards |
| No auth local app | ai-story-maker | `main.py` | Single-user, no accounts |
| No auth local media app | iguana_studio | `comfyui-auto/server.py` | Single-user, no accounts |
| No auth local creative tool | world-builder | `service.py` (future) | Single-user, no accounts |
| Multi-user auth + isolation | companion | `services/auth.py`, `main.py` | scrypt + HMAC cookies + `Ctx` |
| JSON file per entity | companion | `main.py`, `models/schema.py` | Plain JSON state, per-user isolated |
| Path safety | ai-stack | `stack-ui/services/downloads.py`, `inventory.py` | Basename validation, collection-key destinations |
| Path safety | iguana_studio | `comfyui-auto/server.py` | `Path(filename).name` + media suffix allowlist |
| Token handling | ai-stack | `stack-ui/services/hub.py`, `civitai.py` | Bearer headers from env/files, never URLs |
| Allowed-host fetch allowlist | ai-stack | `stack-ui/services/downloads.py` | Refuse arbitrary URLs even server-built |
| Settings file with restricted permissions | world-builder | `engine/meshy.py` (future) | Meshy API key stored in 0600 file |

## Local AI/ML service patterns

| Concern | Repo | File | What it demonstrates |
|---|---|---|---|
| Local TTS (Kokoro + Piper) | companion | `services/tts.py` | ONNX/CPU voice synthesis |
| TTS text cleaning for spoken output | companion | `services/tts.py::_clean()` | Strip narration/quotes/underscores before speaking |
| TTS speed clamping | companion | `services/tts.py` | Clamp speed to [0.5, 1.5] |
| Local STT (faster-whisper) | companion | `services/stt.py` | CPU int8 speech recognition |
| STT VAD + fast beam | companion | `services/stt.py` | `vad_filter=True`, `beam_size=1` for short clips |
| Local embeddings (BGE-small) | companion | `services/embeddings.py` | ONNX/CPU sentence embeddings |
| Background removal (rembg) | companion | `services/expressions.py` | ONNX/CPU cutouts for sprites |
| ComfyUI img2img same-character | companion | `services/comfyui.py`, `services/expressions.py` | Fixed base + per-emotion derivation |
| ComfyUI model-type dispatch | companion | `services/comfyui.py` | FLUX/SDXL/SD 1.5 workflow selection by filename |
| ComfyUI model-type dispatch | iguana_studio | `comfyui-auto/workflows/defaults.py` | Single source of truth for filename-based detection |
| ComfyUI workflow graph builder | iguana_studio | `comfyui-auto/workflows/text2img.py`, `img2img.py`, `flux.py` | API-format graph construction |
| LoRA injection into checkpoint graph | iguana_studio | `comfyui-auto/workflows/lora.py` | Chain loaders and rewire MODEL/CLIP edges |
| Flux Kontext instruction editing | iguana_studio | `comfyui-auto/workflows/kontext.py` | ReferenceLatent + FluxGuidance |
| WAN 2.2 image/video generation | iguana_studio | `comfyui-auto/workflows/video.py` | `4n+1` length clamp, `SaveVideo` output handling |
| PhotoMaker V2 portraits | iguana_studio | `comfyui-auto/workflows/photomaker.py` | InsightFace path, dynamic node IDs |
| VAD + wake word in browser | companion | `static/js/app.js` | RMS gate + transcript prefix matching |
| Barge-in / half-duplex audio | companion | `static/js/app.js`, `services/tts.py` | Stop TTS + abort generation |
| Websocket progress from ComfyUI | iguana_studio | `comfyui-auto/client.py` | `ws://…/ws?clientId=…` + progress messages |
| GBNF grammar for structured JSON | ai-story-maker | `rhapsode/grammar.py` | Constrained quest JSON generation |
| GBNF grammar for scene JSON | world-builder | `engine/prompt_builder.py` (future) | Constrained Godot scene JSON generation |

## Reference artifacts

| Artifact | Repo | File | Add when asking… |
|---|---|---|---|
| Install manifest | pantheon | `install.conf` | What the installer should clone and download |
| Reference orchestrator | pantheon | `refs/stack` | Golden copy of `ai-stack/stack` |
| Reference systemd unit | pantheon | `refs/ai-stack-backends.service` | Golden copy of backend boot unit |
| Reference KoboldCPP backend | pantheon | `refs/koboldcpp/Containerfile`, `refs/koboldcpp/start.sh` | Golden copies of KoboldCPP files |
| Reference dashboard launcher | pantheon | `refs/stack-ui/run-podman.sh` | Golden copy of dashboard launcher |
| Reference provenance service | pantheon | `refs/stack-ui/provenance.py` | Golden copy of provenance recorder |
| User guide shell | pantheon | `refs/user_guide/index.html`, `refs/user_guide/nav.html`, `refs/user_guide/toc.html`, `refs/user_guide/css/style.css` | Shared layout, nav, and styling |
| User guide content | pantheon | `refs/user_guide/*.html` | Per-topic onboarding pages |
| Install build log | ai-stack | `install_log.txt` | What a real `stack install` produced on a host |
| Git ignore rules | ai-stack | `.gitignore` | What runtime/state files are excluded |
| Backend install guides | ai-stack | `koboldcpp/INSTALL.md`, `comfyui/INSTALL.md` | Model shopping list and manual setup steps |
| Dashboard runtime notes | ai-stack | `stack-ui/CLAUDE.md` | Load-bearing flags and systemctl shim rationale |
| Dashboard roadmap | ai-stack | `STACK_UI_PLAN.md` | Phases and design decisions |
| Top-level project conventions | ai-stack | `CLAUDE.md` | Overall ai-stack gotchas and conventions |
| User-facing overview | ai-stack | `README.md` | Layout, install, and basic usage |
| Backend conventions | ai-stack | `comfyui/CLAUDE.md`, `koboldcpp/CLAUDE.md` | Per-backend notes not duplicated in architecture doc |
| User-facing overview | iguana_studio | `README.md` | Product overview (some video details stale) |
| Running conventions | iguana_studio | `comfyui-auto/CLAUDE.md` | Verified runtime topology and known-broken/stale notes |
| Container build | iguana_studio | `comfyui-auto/Containerfile` | Image layout |
| Runtime flags | iguana_studio | `comfyui-auto/run-podman.sh` | Network, ports, mounts |
| ComfyUI client | iguana_studio | `comfyui-auto/client.py` | Queue/poll/download/progress |
| Frontend SPA | iguana_studio | `comfyui-auto/static/index.html` | Entire GUI |
| Companion user guide | companion | `README.md` | Product overview and first run |
| Companion install guide | companion | `INSTALL.md` | Installation and model setup |
| Companion conventions | companion | `CLAUDE.md` | Top-level gotchas and feature set |
| Relationship system reference | companion | `RELATIONSHIP.md` | Shipped relationship behavior |
| Relationship decision log | companion | `RELATIONSHIP_PLAN.md` | Why the system is shaped this way |
| Memory system reference | companion | `MEMORY.md` | Shipped memory behavior |
| Memory decision log | companion | `MEMORY_PLAN.md` | Why memory is shaped this way |
| Prompt budget problem | companion | `PROMPT_BUDGET.md` | Overflow behavior and proposed fix |
| Skills roadmap | companion | `SKILLS_PLAN.md` | Tool-calling design for assistant mode |
| VTuber roadmap | companion | `vtuber-upgrade-plan.md` | Voice/avatar upgrade plan |
| Companion container build | companion | `Containerfile` | Baked models and image layout |
| Companion runtime flags | companion | `run-podman.sh` | Network fallback, TZ, Piper mount |
| Companion compose file | companion | `compose.yaml` | podman-compose equivalent |
| World Builder architecture | world-builder | `docs/world-builder-architecture.md` | Scene-generation design and decisions |
| World Builder task status | world-builder | `docs/task_status_world-builder.md` | Implementation roadmap |

## Files to add when asking about…

### "How do I add a new frontend that talks to KoboldCPP?"
Add:
- `ai-story-maker/services/kobold.py`
- `ai-story-maker/services/prompt_builder.py`
- `ai-story-maker/Containerfile`
- `ai-story-maker/run-podman.sh`
- `ai-stack/stack` (the `reg()` table)

### "How do I add a new backend container?"
Add:
- `ai-stack/koboldcpp/Containerfile`
- `ai-stack/koboldcpp/start.sh`
- `ai-stack/comfyui/Containerfile`
- `ai-stack/comfyui/start.sh`
- `ai-stack/stack` (the `reg()` table)
- `ai-stack/ai-stack-backends.service`

### "How do I add image generation to a frontend?"
Add:
- `ai-story-maker/services/comfyui.py`
- `ai-story-maker/services/prompt_builder.py`
- `ai-story-maker/Containerfile`
- `ai-stack/comfyui/start.sh`
- `iguana_studio/comfyui-auto/workflows/text2img.py`
- `iguana_studio/comfyui-auto/workflows/img2img.py`
- `iguana_studio/comfyui-auto/workflows/flux.py`
- `iguana_studio/comfyui-auto/workflows/defaults.py`

### "How do I build a ComfyUI workflow graph?"
Add:
- `iguana_studio/comfyui-auto/workflows/text2img.py`
- `iguana_studio/comfyui-auto/workflows/img2img.py`
- `iguana_studio/comfyui-auto/workflows/flux.py`
- `iguana_studio/comfyui-auto/workflows/defaults.py`
- `ai-story-maker/services/comfyui.py`

### "How do I inject LoRAs into a ComfyUI workflow?"
Add:
- `iguana_studio/comfyui-auto/workflows/lora.py`
- `iguana_studio/comfyui-auto/workflows/text2img.py`
- `iguana_studio/comfyui-auto/workflows/img2img.py`

### "How do I add video generation with ComfyUI?"
Add:
- `iguana_studio/comfyui-auto/workflows/video.py`
- `iguana_studio/comfyui-auto/client.py`
- `iguana_studio/comfyui-auto/server.py`

### "How do I add instruction-driven image editing?"
Add:
- `iguana_studio/comfyui-auto/workflows/kontext.py`
- `iguana_studio/comfyui-auto/server.py`
- `iguana_studio/comfyui-auto/static/index.html`

### "How do I get step-level progress from ComfyUI?"
Add:
- `iguana_studio/comfyui-auto/client.py`
- `iguana_studio/comfyui-auto/server.py`
- `iguana_studio/comfyui-auto/static/index.html`

### "How do I persist state across container restarts?"
Add:
- `ai-story-maker/run-podman.sh`
- `ai-story-maker/compose.yaml`
- `ai-story-maker/main.py` (data dir setup)
- `ai-story-maker/rhapsode/store.py`
- `companion/run-podman.sh`
- `companion/compose.yaml`
- `companion/main.py`
- `iguana_studio/comfyui-auto/run-podman.sh`
- `world-builder/run-podman.sh` (future)

### "How do I generate Godot scenes from text prompts?"
Add:
- `world-builder/main.py` (future)
- `world-builder/services/prompt_builder.py` (future)
- `world-builder/services/meshy.py` (future)
- `world-builder/godot_builder/` (future)
- `ai-stack/stack` (the `reg()` table)
- `ai-story-maker/rhapsode/grammar.py`

### "How does the narrative engine produce quests?"
Add:
- `ai-story-maker/rhapsode/beats.py`
- `ai-story-maker/rhapsode/planner.py`
- `ai-story-maker/rhapsode/expander.py`
- `ai-story-maker/rhapsode/validator.py`
- `ai-story-maker/rhapsode/grammar.py`
- `ai-story-maker/rhapsode/scoping.py`
- `ai-story-maker/rhapsode/arc.py`

### "How do I adapt a new frontend to the narrative engine?"
Add:
- `ai-story-maker/rhapsode/adapters.py`
- `ai-story-maker/rhapsode/models.py`
- `ai-story-maker/models/schema.py`
- `ai-story-maker/rhapsode/api.py`

### "How do I build a no-build SPA on top of FastAPI?"
Add:
- `ai-story-maker/templates/index.html`
- `ai-story-maker/static/js/app.js`
- `ai-story-maker/static/css/style.css`
- `ai-story-maker/main.py`
- `ai-stack/stack-ui/templates/index.html`
- `ai-stack/stack-ui/static/js/app.js`
- `ai-stack/stack-ui/static/css/style.css`
- `companion/templates/index.html`
- `companion/static/js/app.js`
- `companion/static/css/style.css`
- `companion/main.py`
- `iguana_studio/comfyui-auto/static/index.html`
- `iguana_studio/comfyui-auto/server.py`
- `world-builder/templates/index.html` (future)
- `world-builder/static/js/app.js` (future)
- `world-builder/main.py` (future)

### "How do I build a no-build static HTML user guide?"
Add:
- `pantheon/refs/user_guide/index.html`
- `pantheon/refs/user_guide/nav.html`
- `pantheon/refs/user_guide/toc.html`
- `pantheon/refs/user_guide/css/style.css`
- `pantheon/refs/user_guide/prerequisites.html`
- `pantheon/refs/user_guide/installation.html`
- `pantheon/refs/user_guide/first-login.html`
- `pantheon/refs/user_guide/backends.html`
- `pantheon/refs/user_guide/koboldcpp-models.html`
- `pantheon/refs/user_guide/comfyui-models.html`
- `pantheon/refs/user_guide/stack-commands.html`
- `pantheon/refs/user_guide/ai-ecosystem.html`
- `pantheon/refs/user_guide/companion.html`
- `pantheon/refs/user_guide/rhapsode.html`
- `pantheon/refs/user_guide/iguana-studio.html`
- `pantheon/refs/user_guide/world-builder.html` (future)
- `pantheon/refs/user_guide/vram-and-gaming.html`
- `pantheon/refs/user_guide/updating.html`
- `pantheon/refs/user_guide/troubleshooting.html`
- `pantheon/refs/user_guide/reference.html`

### "How do I add a SQLite-backed sub-service to a FastAPI app?"
Add:
- `ai-story-maker/rhapsode/store.py`
- `ai-story-maker/rhapsode/api.py`
- `ai-story-maker/main.py`

### "How do I add evolving relationships to a frontend?"
Add:
- `ai-story-maker/services/relationship.py`
- `ai-story-maker/services/emotions.py`
- `ai-story-maker/models/schema.py`
- `ai-story-maker/services/prompt_builder.py`
- `ai-story-maker/static/js/app.js`
- `companion/services/relationship.py`
- `companion/models/schema.py`
- `companion/services/prompt_builder.py`
- `companion/static/js/app.js`

### "How do I add long-term memory summarization?"
Add:
- `ai-story-maker/services/memory.py`
- `ai-story-maker/services/prompt_builder.py`
- `ai-story-maker/services/kobold.py`
- `companion/services/memory.py`
- `companion/services/prompt_builder.py`
- `companion/services/kobold.py`

### "How do I add semantic recall / embeddings to a frontend?"
Add:
- `companion/services/embeddings.py`
- `companion/services/memory.py`
- `companion/services/prompt_builder.py`

### "How do I add local TTS / STT to a frontend?"
Add:
- `companion/services/tts.py`
- `companion/services/stt.py`
- `companion/static/js/app.js`
- `companion/Containerfile`
- `companion/run-podman.sh`

### "How do I add browser voice input (push-to-talk + hands-free)?"
Add:
- `companion/static/js/app.js`
- `companion/services/stt.py`
- `companion/services/tts.py`

### "How do I add expression sprites / live portraits?"
Add:
- `companion/services/expressions.py`
- `companion/services/comfyui.py`
- `companion/models/schema.py`
- `companion/static/js/app.js`

### "How do I add multi-user auth with isolated libraries?"
Add:
- `companion/services/auth.py`
- `companion/main.py`
- `companion/models/schema.py`

### "How do I import/export character cards with embedded metadata?"
Add:
- `companion/services/card_io.py`
- `companion/models/schema.py`
- `companion/services/expressions.py`

### "How do I test an LLM-driven engine without making tests flaky?"
Add:
- `ai-story-maker/rhapsode/tests/test_*.py`
- `ai-story-maker/rhapsode/harness/*.py`
- `ai-story-maker/rhapsode/harness/fake_catalog.json`
- `ai-story-maker/rhapsode/harness/fake_dossiers.json`

### "How do I run a quick end-to-end check against a real model?"
Add:
- `ai-story-maker/rhapsode/harness/walk.py`
- `ai-story-maker/rhapsode/harness/plan_batch.py`
- `ai-story-maker/rhapsode/harness/arc_batch.py`
- `ai-story-maker/rhapsode/harness/play.py`

### "How do I add a model download source to the dashboard?"
Add:
- `ai-stack/stack-ui/services/downloads.py`
- `ai-stack/stack-ui/services/inventory.py`
- `ai-stack/stack-ui/services/provenance.py`
- `ai-stack/stack-ui/services/hub.py` or `civitai.py`
- `ai-stack/stack-ui/server.py`

### "How do I read a pinned registry from the orchestrator without duplicating it?"
Add:
- `ai-stack/stack-ui/services/nodes.py`
- `ai-stack/stack` (the `CUSTOM_NODES` array)
- `ai-stack/stack-ui/services/stackctl.py`

### "How do I run a control-plane container that drives the host?"
Add:
- `ai-stack/stack-ui/Containerfile`
- `ai-stack/stack-ui/run-podman.sh`
- `ai-stack/stack-ui/entrypoint.sh`
- `ai-stack/stack-ui/shim/systemctl`
- `ai-stack/stack-ui/CLAUDE.md`

### "How do I secure a loopback-only dashboard?"
Add:
- `ai-stack/stack-ui/server.py`
- `ai-stack/stack-ui/run.py`
- `ai-stack/stack-ui/static/js/app.js`
- `ai-stack/stack-ui/CLAUDE.md`

### "How do I wire a desktop avatar to a frontend?"
Add:
- `ai-stack/stack` (`desktop` verbs)
- `ai-stack/companion/desktop/pantheon-desktop.service`
- `companion/CLAUDE.md` (desktop avatar section)

### "How do I add assistant skills via tool calling?"
Add:
- `companion/SKILLS_PLAN.md`
- `companion/services/kobold.py`
- `companion/services/prompt_builder.py`
- `companion/models/schema.py`

### "How do I add a VRM VTuber avatar?"
Add:
- `companion/vtuber-upgrade-plan.md`
- `companion/services/expressions.py`
- `companion/services/kobold.py`
- `companion/static/js/app.js`

### "How do I bake ML models into a frontend image?"
Add:
- `companion/Containerfile`
- `companion/requirements.txt`
- `companion/run-podman.sh`

### "How do I derive host timezone inside a container?"
Add:
- `companion/run-podman.sh`
- `companion/compose.yaml`
- `companion/Containerfile` (`tzdata` present)

### "How do I drive ComfyUI from a frontend?"
Add:
- `iguana_studio/comfyui-auto/server.py`
- `iguana_studio/comfyui-auto/client.py`
- `iguana_studio/comfyui-auto/workflows/*.py`
- `iguana_studio/comfyui-auto/static/index.html`
- `ai-stack/comfyui/start.sh`
- `ai-stack/comfyui/Containerfile`

### "How do I serve user-generated files safely?"
Add:
- `iguana_studio/comfyui-auto/server.py` (`/outputs/{filename}`, `DELETE /outputs/{filename}`)
- `ai-stack/stack-ui/services/downloads.py`
- `ai-stack/stack-ui/services/inventory.py`

### "How do I proxy backend inventory/capability endpoints?"
Add:
- `iguana_studio/comfyui-auto/server.py` (`/checkpoints`, `/loras`)
- `ai-stack/stack-ui/services/nodes.py`
- `ai-stack/stack-ui/services/inventory.py`

### "How does the bootstrap installer know what to install?"
Add:
- `pantheon/install.conf`
- `pantheon/refs/stack`
- `pantheon/refs/ai-stack-backends.service`
- `pantheon/refs/koboldcpp/Containerfile`
- `pantheon/refs/koboldcpp/start.sh`

### "How is the user guide shipped?"
Add:
- `pantheon/refs/user_guide/*.html`
- `pantheon/refs/user_guide/css/style.css`
- `pantheon/install.conf`

### "How do I prepare a Bazzite host for the stack?"
Add:
- `pantheon/refs/user_guide/prerequisites.html`
- `pantheon/refs/user_guide/installation.html`
- `ai-stack/CLAUDE.md`

### "How do I document backend model setup?"
Add:
- `pantheon/refs/user_guide/koboldcpp-models.html`
- `pantheon/refs/user_guide/comfyui-models.html`
- `pantheon/refs/user_guide/backends.html`

### "How do I document VRAM management and gaming coexistence?"
Add:
- `pantheon/refs/user_guide/vram-and-gaming.html`
- `pantheon/refs/user_guide/troubleshooting.html`
- `pantheon/refs/user_guide/reference.html`
