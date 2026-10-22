# Cross-repo patterns

Reusable recipes and decisions observed across the Narrative Engine umbrella.
Use this as a starting point when a new repo or feature needs to do something
the stack already does.

## Contents

1. [Add a new frontend that talks to KoboldCPP](#add-a-new-frontend-that-talks-to-koboldcpp)
2. [Add a new backend container](#add-a-new-backend-container)
3. [Add image generation to a frontend](#add-image-generation-to-a-frontend)
4. [Add a new ComfyUI workflow or node](#add-a-new-comfyui-workflow-or-node)
5. [Persist state across container restarts](#persist-state-across-container-restarts)
6. [Run a control-plane container that drives the host](#run-a-control-plane-container-that-drives-the-host)
7. [Add a model download source](#add-a-model-download-source)
8. [Add a new app to the `stack` registry](#add-a-new-app-to-the-stack-registry)
9. [Use the narrative engine from another frontend](#use-the-narrative-engine-from-another-frontend)
10. [Mount a FastAPI sub-router with injected dependencies](#mount-a-fastapi-sub-router-with-injected-dependencies)
11. [Build a vanilla JS SPA that consumes FastAPI](#build-a-vanilla-js-spa-that-consumes-fastapi)
12. [Secure a loopback-only dashboard](#secure-a-loopback-only-dashboard)
13. [Add multi-user auth with isolated libraries](#add-multi-user-auth-with-isolated-libraries)
14. [Add an evolving relationship system to a frontend](#add-an-evolving-relationship-system-to-a-frontend)
15. [Add long-term memory summarization](#add-long-term-memory-summarization)
16. [Add semantic recall to memory](#add-semantic-recall-to-memory)
17. [Add local TTS and STT](#add-local-tts-and-stt)
18. [Add browser voice input (push-to-talk + hands-free)](#add-browser-voice-input-push-to-talk--hands-free)
19. [Add expression sprites / live portraits](#add-expression-sprites--live-portraits)
20. [Bake ML models into a frontend image](#bake-ml-models-into-a-frontend-image)
21. [Classify text into a bounded label set](#classify-text-into-a-bounded-label-set)
22. [Embed structured metadata in PNG files](#embed-structured-metadata-in-png-files)
23. [Test an LLM-driven component without flaky tests](#test-an-llm-driven-component-without-flaky-tests)
24. [Read a pinned registry from the orchestrator without duplicating it](#read-a-pinned-registry-from-the-orchestrator-without-duplicating-it)
25. [Build a ComfyUI workflow graph from parameters](#build-a-comfyui-workflow-graph-from-parameters)
26. [Inject LoRAs into an existing ComfyUI workflow](#inject-loras-into-an-existing-comfyui-workflow)
27. [Get step-level progress from ComfyUI](#get-step-level-progress-from-comfyui)
28. [Proxy backend capability / inventory endpoints](#proxy-backend-capability--inventory-endpoints)
29. [Serve generated files with path traversal protection](#serve-generated-files-with-path-traversal-protection)
30. [Generate Godot scenes from text prompts](#generate-godot-scenes-from-text-prompts)
31. [Ship a bootstrap installer repo with reference snapshots](#ship-a-bootstrap-installer-repo-with-reference-snapshots)
32. [Build a no-build static HTML user guide](#build-a-no-build-static-html-user-guide)
33. [Document OS-specific prerequisites and install quirks](#document-os-specific-prerequisites-and-install-quirks)

---

## Add a new frontend that talks to KoboldCPP

### Pattern

A FastAPI (or similar) container on `ai-net` that calls KoboldCPP by DNS name
(`koboldcpp:5001`). The frontend container binds to all interfaces on its own
port and is registered in `ai-stack`'s `stack` registry.

### Reference implementation

- `ai-story-maker/main.py` — FastAPI app, route registration
- `ai-story-maker/services/kobold.py` — streaming + non-streaming KoboldCPP client
- `ai-story-maker/services/prompt_builder.py` — prompt construction
- `ai-story-maker/Containerfile` — Python 3.12-slim image
- `ai-story-maker/run-podman.sh` — production launcher

### Steps

1. Create a `Containerfile` based on `python:3.12-slim` or equivalent.
2. Add a KoboldCPP client module.
   - Use `/v1/chat/completions` for streaming chat.
   - Use `/api/v1/generate` for non-streaming classifier/summary calls.
   - Wrap non-streaming prompts in ChatML with a prefilled empty `<think>` block
     if using Qwen3-style reasoning models.
3. Add a prompt-builder appropriate to the frontend's interaction model.
4. Create `run-podman.sh` that:
   - Builds if missing
   - Joins `ai-net`
   - Mounts any needed `data/` subdirectories with `:z`
   - Removes any existing container of the same name before starting
5. Add an entry to `ai-stack/stack` `reg()` table with label, port, kind, and
   health URL.
6. Add a `start.sh` or equivalent if the frontend needs runtime setup.

### Gotchas

- Do not use `max_tokens` with KoboldCPP's native `/api/v1/generate`; it uses
  `max_length`.
- The OpenAI-compatible and native endpoints have different parameter names and
  streaming formats.
- If you need grammar or reproducible seed, use the native endpoint only.

---

## Add a new backend container

### Pattern

A container with a `Containerfile` and `start.sh`, registered in `ai-stack/stack`,
with a health URL and a `--restart=on-failure:5` policy.

### Reference implementation

- `ai-stack/koboldcpp/Containerfile`, `ai-stack/koboldcpp/start.sh`
- `ai-stack/comfyui/Containerfile`, `ai-stack/comfyui/start.sh`
- `ai-stack/stack` (the `reg()` table)

### Steps

1. Create a directory under the umbrella (e.g., `newbackend/`).
2. Write a `Containerfile`:
   - Pin a version via `ARG`.
   - Use a base image with needed runtime libraries.
   - Expose the service port.
   - Add a `HEALTHCHECK` that probes the health URL.
   - Run `start.sh` as the command.
3. Write a `start.sh`:
   - Read any persistent config from the bind-mounted state dir.
   - Launch the service on `--network ai-net` and the exposed port.
   - Use CDI (`--device nvidia.com/gpu=all`) if GPU is needed.
4. Add the backend to `ai-stack/stack` `reg()` with:
   - `key`, `label`, `port`, `kind='container'`, `health_url`
5. Add `start_app` handling in `ai-stack/stack` if it needs special launch logic.

### Gotchas

- Use `--restart=on-failure:5`, not `always`, so deliberate `podman stop` works.
- If SELinux blocks CDI-injected devices, add `--security-opt label=disable`.
- Do not bind-mount model dirs with `:z` if labeling is disabled; relabeling can
  walk huge trees on every start.

---

## Add image generation to a frontend

### Pattern

Build a ComfyUI workflow JSON, POST it to `/prompt`, poll `/history/{prompt_id}`,
and fetch the PNG from `/view`.

### Reference implementation

- `ai-story-maker/services/comfyui.py`
- `companion/services/comfyui.py`
- `iguana_studio/comfyui-auto/workflows/text2img.py`
- `iguana_studio/comfyui-auto/workflows/img2img.py`
- `iguana_studio/comfyui-auto/workflows/flux.py`
- `iguana_studio/comfyui-auto/workflows/defaults.py`

### Steps

1. Accept user parameters (checkpoint, style, dimensions, steps, CFG, sampler,
   scheduler, seed).
2. Merge with saved defaults; auto-select first checkpoint if none given.
3. Apply style presets as positive suffix / negative prefix.
4. Detect model type from filename (FLUX, SDXL, SD 1.5) and dispatch to the right
   workflow builder.
5. POST workflow JSON to `http://host.containers.internal:8188/prompt`
   (or `http://comfyui:8188/prompt` when the backend is on `ai-net`).
6. Poll `/history/{prompt_id}` until outputs appear or timeout.
7. GET `/view?filename=...&type=output` for the PNG bytes.
8. Return base64 PNG to the caller.

### Gotchas

- ComfyUI binds to host loopback by default, so from a container use
  `host.containers.internal:8188`, not `comfyui:8188`.
- Filename-based model detection is brittle; misnamed checkpoints get the wrong
   workflow.
- ComfyUI holds VRAM after generation; switch back to an LLM and you may need to
  call `/free` with `unload_models` and `free_memory`.
- Long generations are poll-only unless you add a websocket progress watcher.
- FLUX workflows need special nodes (`CLIPTextEncodeFlux`, `ModelSamplingFlux`,
  `EmptySD3LatentImage`) and `cfg=1.0` with guidance baked into the conditioning.

---

## Add a new ComfyUI workflow or node

### Pattern

Add a new `_build_*_workflow()` function in the frontend's ComfyUI client and
wire it into the model-type dispatcher.

### Reference implementation

- `ai-story-maker/services/comfyui.py::_build_sd15_workflow()`
- `ai-story-maker/services/comfyui.py::_build_sdxl_workflow()`
- `ai-story-maker/services/comfyui.py::_build_flux_workflow()`
- `companion/services/comfyui.py`
- `iguana_studio/comfyui-auto/workflows/text2img.py`
- `iguana_studio/comfyui-auto/workflows/img2img.py`
- `iguana_studio/comfyui-auto/workflows/flux.py`
- `iguana_studio/comfyui-auto/workflows/kontext.py`
- `iguana_studio/comfyui-auto/workflows/video.py`
- `iguana_studio/comfyui-auto/workflows/photomaker.py`

### Steps

1. Implement a function that returns a ComfyUI workflow dict with unique node IDs.
2. Add custom-node Python dependencies to `comfyui/Containerfile` if they must
   survive container recreation.
3. Add detection logic (e.g., a new filename pattern) in `is_flux()` / `is_sdxl()`
   or add an explicit model-type selector in the UI.
4. Add default sampler/scheduler/dimensions/steps/CFG in
   `get_checkpoint_defaults()`.

### Gotchas

- Custom nodes themselves can be bind-mounted, but their Python deps must be
  baked into the image or they vanish on container recreation.
- FLUX uses `CLIPTextEncodeFlux`, `ModelSamplingFlux`, `EmptySD3LatentImage`, and
  `cfg=1.0` with guidance in the conditioning node.
- Some workflows need special output handling (e.g. `SaveVideo` reports under
  `images` with `"animated": [true]`).

---

## Persist state across container restarts

### Pattern

Create host directories under `data/`, volume-mount them with `:z`, and write
files atomically (`.tmp` + rename for JSON; SQLite commits for relational data).

### Reference implementation

- `ai-story-maker/run-podman.sh` (mounts `data/sessions`, `data/scenarios`, `data/characters`, `data/rhapsode`)
- `ai-story-maker/compose.yaml`
- `ai-story-maker/main.py` (creates `data/` subdirs at startup)
- `ai-story-maker/rhapsode/store.py` (SQLite persistence)
- `companion/run-podman.sh` (mounts `data/` as one bind)
- `companion/compose.yaml`
- `companion/main.py`
- `iguana_studio/comfyui-auto/run-podman.sh` (mounts `outputs/`, `temp/`)
- `world-builder/run-podman.sh` (future: mounts `data/scenes/`, `data/library/`, `templates/`, `godot_builder/`)

### Steps

1. At app startup, ensure `data/<subdir>` exists (create if missing).
2. In the production launcher, `mkdir -p` the same directories before running.
3. Mount each subdirectory with `-v "$SCRIPT_DIR/data/X:/app/data/X:z"`.
   - Companion mounts the whole `data/` directory as one volume.
   - Iguana Studio mounts `outputs/` and `temp/` directly.
   - World Builder mounts `data/scenes/` and `data/library/` plus `templates/` and `godot_builder/`.
4. For JSON files, write to `.tmp` and rename.
5. For high-volume relational data, use SQLite; set `check_same_thread=False` if
   FastAPI serves from a different thread than creation, and serialize with an
   `RLock`.

### Gotchas

- Only immediate subdirectories of `data/` should be volume-mounted, not `data/`
  itself, so different subdirs can have different lifecycles. (Companion
  intentionally breaks this rule because all subdirs share the same lifecycle.)
- A missing mount causes silent data loss on container recreation.
- `compose.yaml` and `run-podman.sh` must agree on which subdirs are mounted.

---

## Run a control-plane container that drives the host

### Pattern

A containerized dashboard that controls the host's Podman engine and user
systemd. It installs only the Podman *client*, mounts the host socket and D-Bus,
and uses a `systemctl` shim to translate CLI verbs into D-Bus calls.

### Reference implementation

- `ai-stack/stack-ui/Containerfile` — image build with podman-remote-static
- `ai-stack/stack-ui/run-podman.sh` — load-bearing run flags
- `ai-stack/stack-ui/entrypoint.sh` — runtime HOME/XDG creation for `keep-id`
- `ai-stack/stack-ui/shim/systemctl` — `systemctl --user` → D-Bus translation
- `ai-stack/stack-ui/CLAUDE.md` — full rationale

### Steps

1. Build from `python:3.12-slim` (or equivalent).
2. Install the static Podman *remote* client, pinned to the host engine version.
   - Do not install a full engine; the container must not run containers itself.
3. Install a `systemctl` shim on PATH ahead of the real binary.
4. At runtime:
   - Run with `--network=host` so `localhost` health probes hit the host.
   - Mount the **directory** containing `podman.sock`, not the socket file.
   - Mount the host session D-Bus socket.
   - Use `--userns=keep-id` so D-Bus `EXTERNAL` auth sees the host uid.
   - Mount the ecosystem at its real host path (remote client resolves `-v`
     on the host).
5. In `entrypoint.sh`, create `$HOME` and `$XDG_RUNTIME_DIR` at runtime because
   the uid is not known at build time.
6. Implement the shim for exactly the `systemctl --user` verbs your orchestrator
  uses; exit 2 for anything else rather than silently fail.

### Gotchas

- A file bind-mount of `podman.sock` pins the inode; when the host socket is
  recreated, the container holds a dead inode and every podman call fails with
  "connection refused" while the dashboard page still loads.
- The real `systemctl --user` uses systemd's private socket, which refuses peers
  from another user namespace. The session bus works because `keep-id` makes the
  host-visible uid match.
- `--network=host` means the dashboard binds the host loopback; pair this with
  Host/Origin guards and a custom write header until auth is added.
- The static remote client resolves `-v` and build-context paths on the **host**
  engine, so tidy container-only paths like `/eco` silently produce broken mounts.
- Creating `HOME` at runtime is required because a build-time `HOME` would be
  owned by root and the podman client refuses to use it.

---

## Add a model download source

### Pattern

Add a resolver module under `stack-ui/services/` that maps source parameters to a
download destination, then add a route in `stack-ui/server.py`.

### Reference implementation

- `ai-stack/stack-ui/services/hub.py`
- `ai-stack/stack-ui/services/civitai.py`
- `ai-stack/stack-ui/services/downloads.py`
- `ai-stack/stack-ui/services/inventory.py`
- `ai-stack/stack-ui/services/provenance.py`

### Steps

1. Implement a resolver that takes repo/version/filename/kind and returns a
   download URL and destination collection key.
2. Use `inventory.safe_new_target()` to choose a destination path.
   - Validate the name is a basename, matches the collection's allowed
     extensions, and does not escape the target directory.
3. Fetch only from an explicit allowlist of hosts
   (`huggingface.co`, `civitai.com`, `*.civitai.com`) even though the URL is
   built server-side.
4. Write to `<name>.part`; on verified completion, atomically rename to `<name>`.
5. Send bearer tokens (`HF_TOKEN`, `CIVITAI_TOKEN`) from env/files, never as
   query parameters.
6. Call `provenance.record()` to save origin metadata.
7. Call `inventory.invalidate()` to clear cached listings.
8. Add a route in `server.py` and wire it into the dashboard.

### Gotchas

- Downloads are single-slot: refuse a second download rather than queue it.
- Cancelling leaves the `.part` so the next attempt can resume via `Range`.
- A wrong-size completion or short read must be treated as an error, not a
  rename.
- A missing or unreadable provenance store must degrade to "no entry", never
  block a listing.

---

## Add a new app to the `stack` registry

### Pattern

Edit the `reg()` table at the top of `ai-stack/stack`, then add any special
`start_app`/`install_app` logic needed.

### Reference implementation

- `ai-stack/stack` (top of file)
- `docs/world-builder-architecture.md` §3 — `worldbuilder` registry entry example

### Steps

1. Add one row to `reg()` with:
   - `key` — short name used on CLI
   - `label` — display name
   - `port` — service port
   - `kind` — `'container'`, `'proc'`, etc.
   - `health_url` — path used for status checks
   - `purpose` — one-line description
2. If it is a frontend, add a `FRONTENDS` entry if the registry distinguishes
   frontends from backends.
3. Implement `start_app(key)` and any `install_*()` helpers.
4. Add container-specific logic (e.g., network, mounts, env vars) in the
   start helper.

### Gotchas

- The registry is the single source of truth; the dashboard and install/status
  code read it.
- Health URLs must actually respond or the app will show as down.

---

## Use the narrative engine from another frontend

### Pattern

The engine is intentionally decoupled: it takes a `WorldCatalog` and `Dossier`
and returns `Arc`/`Quest` objects. The consuming frontend supplies adapter
functions for loading/saving sessions and provides a KoboldCPP URL.

### Reference implementation

- `ai-story-maker/rhapsode/api.py` — FastAPI router with injected dependencies
- `ai-story-maker/rhapsode/adapters.py` — `Scenario` → `WorldCatalog`/`Dossier`
- `ai-story-maker/main.py` — mounts the router with `EngineDeps`

### Steps

1. Import or copy the `rhapsode/` package into the new frontend.
2. Do **not** let `rhapsode/` import from the frontend; keep the dependency one-way.
3. Implement adapter functions:
   - `load_session(session_id) -> StorySession`-like object
   - `save_session(session)`
   - `kobold_url() -> str`
   - `store` (a `Store` instance or equivalent)
4. Build the router with `build_router(EngineDeps(...))`.
5. Mount the router under `/api/sessions/{id}/...` or another suitable prefix.
6. Provide a UI that lets users furnish a world, pick a quest-giver, plan an arc,
   and expand beats one at a time.

### Gotchas

- The engine expects catalog IDs that it did not invent; use `worldgen.py` or
  hand-author them.
- Arcs are session-scoped; deleting a session should drop its arcs.
- Relationship deltas (`rel.*`) must be applied by the frontend's relationship
   system; the engine only emits them.

---

## Mount a FastAPI sub-router with injected dependencies

### Pattern

Keep a package decoupled from the host app by defining an `EngineDeps`-style
dataclass of callables, building a router from those deps, and mounting it in the
host FastAPI app.

### Reference implementation

- `ai-story-maker/rhapsode/api.py`
- `ai-story-maker/main.py`

### Steps

1. In the sub-package, define a dataclass of dependencies:
   - `load_session`, `save_session`, `kobold_url`, `store`, etc.
2. Implement `build_router(deps)` that returns an `APIRouter`.
3. Attach any long-lived resources to the router object itself (e.g.
   `router.llm_holder`) so the host can close them in its lifespan handler.
4. In the host app, create the deps with closures over host state and mount the
   router with `app.include_router(engine_router)`.

### Gotchas

- The sub-package must not import from the host app; pass everything through
  `deps`.
- If a dep returns mutable state, be careful about concurrency — FastAPI may
  serve requests from different threads.

---

## Build a vanilla JS SPA that consumes FastAPI

### Pattern

A single HTML shell (`templates/index.html`), one CSS file, and one JS file that
fetches from FastAPI endpoints and uses SSE for streaming responses. No build
step, no framework.

### Reference implementation

- `ai-story-maker/templates/index.html`
- `ai-story-maker/static/js/app.js`
- `ai-story-maker/static/css/style.css`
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

### Steps

1. Serve the SPA shell from a Jinja2 template at `/`.
2. Serve static assets with `StaticFiles`.
3. Use a single global `state` object in JS.
4. Wrap API calls in a small helper (`api.get`, `api.post`, etc.).
5. For streaming, use `fetch()` + `ReadableStream` or `EventSource` and parse
   `data: ...` SSE lines.
6. Render modals/panels by toggling classes rather than routing.
7. For richer UIs, use modal overlays and in-pane sections instead of separate
   pages. Typical modals: editor, gallery, settings, memory, help, admin.

### Gotchas

- Large JS files are hard to navigate; keep related UI areas grouped with
  comments.
- SSE parsing by hand is error-prone; keep the line-reader simple and tested.
- Global state can race if multiple async operations touch the same object;
  disable buttons during long operations.
- If the app can mutate state, require a custom header (`X-Stack-UI: 1`) on
  writes and pair it with Host/Origin checks.
- A minimal markdown renderer is fine for chat (*italics* only), but TTS will
  need separate cleanup for code/tables/headings/actions.
- Cache-bust static assets by passing a query parameter (`?v=<hash>`) from the
  template.
- For async-populated selects (e.g. checkpoint list), stash saved state and
  restore after the fetch to avoid overwriting the user's last choice.

---

## Secure a loopback-only dashboard

### Pattern

A privileged local dashboard that has no auth. Bind it to loopback only, add
layered guards against confused-deputy browser attacks, and disable UI controls
while a mutation is in flight.

### Reference implementation

- `ai-stack/stack-ui/server.py` — Host/Origin/custom-header middleware
- `ai-stack/stack-ui/run.py` — refuses non-loopback binds
- `ai-stack/stack-ui/static/js/app.js` — sends `X-Stack-UI: 1`, disables buttons
- `ai-stack/stack-ui/CLAUDE.md` — rationale

### Steps

1. In the launcher, refuse to bind any address other than `127.0.0.1`,
   `localhost`, or `::1`.
2. Add a middleware that:
   - Validates the `Host` header against an allowlist of loopback names.
   - For non-read methods, validates `Origin` against the same allowlist.
   - For non-read methods, requires a custom header like `X-Stack-UI: 1`.
3. Serve the SPA with `Cache-Control: no-store` on the HTML so a stale shell
   cannot point at updated assets.
4. In the browser client, send the custom header on every mutating request and
   disable buttons during long-running actions.

### Gotchas

- Host/Origin guards are not a substitute for auth; they are what make
  loopback-only defensible until auth is added.
- A cross-origin form POST cannot set a custom header; requiring one blocks
  simple CSRF.
- Anything that can set a custom header is forced through a CORS preflight, so
  not answering preflight blocks it.
- `Cache-Control: no-store` on the HTML prevents browsers from reusing a stale
  shell that names old asset URLs.

---

## Add multi-user auth with isolated libraries

### Pattern

Local-first multi-user accounts with per-user isolated data directories,
password hashing, and signed session cookies.

### Reference implementation

- `companion/services/auth.py` — scrypt + HMAC-signed cookies
- `companion/main.py` — `current_user`, `require_admin`, `get_ctx` dependencies
- `companion/models/schema.py` — `User` model

### Steps

1. Add a `User` model with username, role, and scrypt hash + salt.
2. Implement password hashing and verification with stdlib `hashlib.scrypt`.
3. Generate a persistent signing secret at first start (`data/auth/secret`).
4. Issue HMAC-signed tokens (`uid.exp.sig`) as HttpOnly cookies.
5. Add FastAPI dependencies to enforce auth and admin roles.
6. Resolve a per-request `Ctx` from the signed token that points to
   `data/u/<uid>/`.
7. Seed a first admin account on first run with a random password, written to a
   file with restrictive permissions and printed to logs.

### Gotchas

- Never log or return password hashes.
- Keep scrypt parameters in sync between `auth.py` and stored hashes; changing
  them invalidates existing passwords.
- The app may publish on all interfaces, so there must be no baked default
  admin password.
- Deleting a user should remove their whole `data/u/<uid>` tree.

---

## Add an evolving relationship system to a frontend

### Pattern

Port/adapt the Companion relationship model: per-(NPC × persona) axes, classify
each AI reply for emotional valence, update the axes, and inject a descriptor of
the current state into the system prompt.

### Reference implementation

- `ai-story-maker/services/relationship.py` — axis model, update, stages, milestones
- `ai-story-maker/services/emotions.py` — emotion classifier + valence
- `ai-story-maker/models/schema.py` — `Relationship`, `RelationshipPreset`, `Persona`
- `ai-story-maker/services/prompt_builder.py` — `relationship_block()` injection
- `ai-story-maker/static/js/app.js` — relationship strip UI
- `companion/services/relationship.py` — source implementation
- `companion/models/schema.py` — `Relationship`, `RelationshipPreset`
- `companion/services/prompt_builder.py` — descriptor/boundary injection
- `companion/static/js/app.js` — relationship strip UI

### Steps

1. Add `Relationship`, `RelationshipPreset`, and `Persona` models to the schema.
2. Seed a session-scoped `Relationship` for each NPC at session creation or first
   turn, either neutral or from the character's `seed_relationship` preset.
3. After each AI reply:
   - Classify the emotion of the reply (e.g., with a small bounded KoboldCPP call).
   - Map the emotion to a valence in [-1, 1].
   - Update the relationship axes for every NPC mentioned in recent context.
4. Inject a `descriptor()` paragraph into the system prompt for on-scene NPCs so
   the model portrays the relationship at its current level.
5. Surface the state in the UI (stage label + axis bars) and update it from the
   streaming `done` payload.

### Gotchas

- Keep the relationship state session-scoped; do not leak it across adventures
   unless that is an explicit design goal.
- The classifier is another LLM call on the critical path; a slow classifier
  delays the `done` event.
- `descriptor()` output can get long; only inject it for NPCs actually in play.

---

## Add long-term memory summarization

### Pattern

When un-summarized history grows past a threshold, fold the oldest turns into a
rolling summary via a bounded KoboldCPP call, then inject that summary into the
system prompt and slice the message window so nothing is duplicated.

### Reference implementation

- `ai-story-maker/services/memory.py`
- `ai-story-maker/services/prompt_builder.py`
- `ai-story-maker/services/kobold.py`
- `companion/services/memory.py`
- `companion/services/prompt_builder.py`
- `companion/services/kobold.py`

### Steps

1. Track `last_summarized_index` in the session's `MemoryState`.
2. After each AI turn, check if `len(messages) - last_summarized_index` exceeds a
   threshold (e.g., 24).
3. If so, collect the oldest turns (e.g., all but the most recent 12).
4. Send them to KoboldCPP with a "summarize the adventure so far" prompt.
5. Store the result in `memory.summary`.
6. In the prompt builder, append `STORY SO FAR: <summary>` to the system prompt.
7. When building history, start from `last_summarized_index` so summarized turns
   are not also included verbatim.

### Gotchas

- Use the native `/api/v1/generate` endpoint with `max_length`, not `max_tokens`.
- Make summarization best-effort; failures should never block the chat turn.
- The summary itself consumes tokens, so keep it concise and bounded.
- For cross-session memory, also fold the session summary into a per-pairing
   `CharacterMemory` on a second trigger (idle sweep).

---

## Add semantic recall to memory

### Pattern

Embed user turns with a local CPU sentence embedder, store them in a vector
index, and retrieve snippets that are significantly above the median similarity
for the query.

### Reference implementation

- `companion/services/embeddings.py`
- `companion/services/memory.py` (`longterm_block()` and fold/index paths)
- `companion/services/prompt_builder.py`

### Steps

1. Run a small sentence embedding model (e.g., BGE-small-en-v1.5) on CPU via ONNX.
2. **Pool the CLS token** (position 0), not the mean — BGE is trained for CLS
   pooling and mean pooling silently degrades ranking.
3. L2-normalize embeddings so dot product equals cosine similarity.
4. Add the asymmetric query prefix when encoding queries.
5. Index **user turns only**; skip assistant replies to avoid diluting the signal.
6. On each fold/sweep, update the vector index so it stays in sync with
   long-term memory.
7. At query time, compute similarities and apply a **margin gate**: the best hit
   must exceed the median by a tuned margin, plus a loose minimum score.
8. Drop any retrieved snippet whose text already appears in the long-term block.
9. Make every step best-effort: missing model, onnxruntime failure, or corrupt
  index degrades to "no recall block".

### Gotchas

- BGE absolute scores are not calibrated; a fixed floor either lets greetings
  through or drops real hits.
- Index only user turns; assistant replies restate the user wrapped in
  personality and raise the median similarity.
- Re-index facts wholesale when they are edited/deleted; diffing is not worth
  the complexity.
- Cap vectors and evict oldest turns first; protect curated facts from eviction.

---

## Add local TTS and STT

### Pattern

Run ONNX/CPU TTS and a small whisper STT model inside the frontend container so
voice I/O stays local and off the GPU.

### Reference implementation

- `companion/services/tts.py` — Kokoro + Piper
- `companion/services/stt.py` — faster-whisper `base.en`
- `companion/static/js/app.js` — chunked streaming playback + barge-in
- `companion/Containerfile` — bakes Kokoro, whisper, rembg, BGE-small models

### Steps

1. Bake the TTS/STT models into the image so they do not download at runtime.
2. Provide a single `/api/tts` endpoint that accepts text + voice id and returns
   WAV bytes. Route `piper:<name>` to Piper, everything else to Kokoro.
3. Clean the text before synthesis:
   - Strip `*action*` narration.
   - Remove quotes and underscores.
   - Collapse whitespace.
4. Clamp the speaking speed to a safe range (e.g., `[0.5, 1.5]`) so neither
   engine receives a nonsensical value.
5. Provide `/api/stt` that accepts multipart audio and returns transcribed text.
   - Use VAD filtering and `beam_size=1` for short clips.
   - Decode the container directly with PyAV so no system `ffmpeg` is needed.
6. In the browser, enqueue and prefetch WAV chunks, play via Web Audio, and
   drive lip-sync from amplitude.
7. Implement barge-in: a new user message stops playback and aborts the in-flight
   chat stream.
8. For hands-free mode, use an in-browser RMS energy gate; disable the mic while
   TTS is playing to prevent self-hearing.

### Gotchas

- Piper voices carry their own sample rate and may need per-voice gain tuning.
- Normalizing Piper audio per-chunk pumps the level and breaks amplitude-based
  lip-sync; use a fixed gain instead.
- The STT model is CPU int8 to keep VRAM free for KoboldCPP and ComfyUI.
- Assistant cards should speak everything; roleplay cards should speak only
  quoted dialogue.
- The browser's speech pipeline also needs text cleanup for code blocks,
  markdown tables, headings, list markers, and smart quotes.

---

## Add browser voice input (push-to-talk + hands-free)

### Pattern

Capture microphone audio in the browser, send it to an STT endpoint, and decide
when to start/stop recording. Provide both a momentary push-to-talk button and
an optional hands-free mode with an in-browser energy gate.

### Reference implementation

- `companion/static/js/app.js`
- `companion/services/stt.py`
- `companion/services/tts.py`

### Steps

1. Request `getUserMedia({ audio: true })` once and reuse the stream.
2. Push-to-talk:
   - Start a `MediaRecorder` on `pointerdown`.
   - Stop on `pointerup`/`pointerleave`/`pointercancel`.
   - On stop, post the blob to `/api/stt` and send the transcript as a chat
     message.
3. Hands-free:
   - Create an `AnalyserNode` from the mic stream.
   - On each animation frame, compute RMS.
   - When RMS exceeds a threshold and TTS is not active, start a `MediaRecorder`.
   - When RMS stays below threshold for a silence timeout, stop recording.
   - Apply a wake-word gate after transcription: drop utterances that do not
     start with the configured phrase (blank wake word means accept everything).
4. Barge-in:
   - Push-to-talk and recognized wake-word speech should stop TTS playback and
     abort the in-flight chat stream.
5. Self-suppression:
   - In hands-free mode, ignore mic input entirely while TTS is playing and for
     a short hangover tail after it stops.

### Gotchas

- Browser autoplay rules require a user gesture before AudioContext can resume.
- MediaRecorder output is usually WebM/Opus; make sure the backend decoder
  handles it (PyAV with faster-whisper does).
- Pointer events on mobile can be finicky for hold-to-talk; set
  `touch-action: none` and `user-select: none` on the button.
- RMS threshold and silence timeout vary by room/mic; expose them in a settings
  modal.
- Normalize smart quotes to straight quotes *after* STT if you will do quote
  detection downstream.
- Do not try echo cancellation in software for hands-free; full half-duplex
  (mute mic while speaking) is more reliable than ducking.

---

## Add expression sprites / live portraits

### Pattern

Generate a base portrait once, derive per-emotion sprites via ComfyUI img2img,
cut transparent backgrounds, and swap the in-chat portrait based on running mood.

### Reference implementation

- `companion/services/expressions.py` — classify + orchestrate sprite generation
- `companion/services/comfyui.py` — img2img workflow
- `companion/models/schema.py` — `CharacterCard.expressions`
- `companion/static/js/app.js` — portrait swap + expression preview

### Steps

1. Generate or upload a base portrait.
2. For each emotion in Core 8 / Full 28, build an img2img workflow from the base
   with a fixed seed per card so results are reproducible.
3. Run rembg to remove the background so sprites overlay cleanly.
4. Store sprites as base64 in `card.expressions`.
5. After each reply, classify the emotion and update the running mood.
6. Render the sprite whose label matches the current mood; fallback to neutral.

### Gotchas

- Lower denoise keeps likeness closer to the base; higher denoise lets emotion
  show more.
- img2img from an uploaded portrait still restyles toward the checkpoint, so
  likeness drifts; document this limitation.
- Batch regen and single-sprite regen must use the same base source.
- The same checkpoint/style should be used for a card's whole set to keep the
  character consistent.
- Classify into the card's actual sprite set, not a global emotion vocabulary.

---

## Bake ML models into a frontend image

### Pattern

Download ML artifacts at image build time so the container is self-contained at
runtime and does not depend on external model downloads or mounts.

### Reference implementation

- `companion/Containerfile` — bakes TTS, STT, embeddings, rembg models
- `companion/requirements.txt` — Python dependencies

### Steps

1. In the `Containerfile`, install the runtime system libraries the models need
   (e.g., `espeak-ng` for Piper, `libsndfile1` for WAV I/O).
2. Download or trigger-download each model to a known path under `/app/models/`.
3. Set environment variables pointing at the baked paths.
4. Keep optional or user-provided models (e.g., custom voices) as runtime mounts.
5. Document the first-build download size.

### Gotchas

- Baked models increase image size; first build downloads ~850 MB for Pantheon.
- Mounted models (Piper voices) need the host directory to exist or the mount
  will fail; make the mount optional in the launcher.
- Avoid baking user data or mutable state into the image.
- Update `.containerignore` to exclude `data/`, `models/`, dev artifacts, and
  build wrappers from the build context.

---

## Classify text into a bounded label set

### Pattern

Use a small local LLM call to pick one label from an explicit, caller-supplied
vocabulary. Keep the prompt tiny, temperature at 0, and validate against the
allowed set with a substring fallback.

### Reference implementation

- `companion/services/expressions.py::classify()`
- `ai-story-maker/services/emotions.py`

### Steps

1. Accept the text to classify and a `labels` list.
2. Build a minimal prompt: "choose the single best emotion from: <labels>".
3. Call the native `/api/v1/generate` endpoint with `max_length` small,
   `temperature=0.0`, and no repetition penalty.
4. Normalize the reply (lowercase, strip punctuation, first word).
5. If the normalized word is in `labels`, return it.
6. Otherwise, do a substring scan of the raw reply against `labels`.
7. Return a default (usually the first label or `"neutral"`) on any failure.

### Gotchas

- The model may emit `"happy."` or `"very happy"`; normalization + substring
  fallback catches common variants.
- Keep `max_length` tiny; this is on the critical path for streaming `done` events.
- For reasoning models, prefilling an empty `<think>` block prevents the model
  from spending tokens on reasoning before the answer.
- The vocabulary should match what the rest of the app can actually act on
  (e.g., the emotions that have sprites).

---

## Embed structured metadata in PNG files

### Pattern

Serialize a JSON payload, base64-encode it, and store it in a PNG `tEXt` chunk.
Use a conventional chunk keyword so other tools can find it. Keep import robust
to both the embedded PNG form and a plain JSON file.

### Reference implementation

- `companion/services/card_io.py`

### Steps

1. Define a spec dict with a `spec` version tag and a `data` object.
2. Serialize to JSON, base64-encode, and add as a PNG `tEXt` chunk via
   `PngImagePlugin.PngInfo`.
3. Use the V2 keyword (`chara`) for wide compatibility; add the V3 keyword
   (`ccv3`) when exporting V3.
4. On import, try JSON first, then PNG; within PNG, prefer `ccv3` over `chara`.
5. Preserve the raw PNG bytes as the card portrait on import.

### Gotchas

- Not all PNG libraries preserve arbitrary text chunks on re-save; use Pillow's
  `PngInfo` explicitly when exporting.
- A base64-encoded spec can be large; it is still tiny compared to the image.
- Always provide a plain-JSON fallback import path for tooling/debugging.

---

## Test an LLM-driven component without flaky tests

### Pattern

Split the problem: unit-test the deterministic invariants and structure, and use
LLM-backed "harness" scripts for quality/tuning.

### Reference implementation

- `ai-story-maker/rhapsode/tests/test_grammar.py` — grammar unrepresentability
- `ai-story-maker/rhapsode/tests/test_validator.py` — semantic checks
- `ai-story-maker/rhapsode/tests/test_arc.py` — state machine invariants
- `ai-story-maker/rhapsode/tests/test_store.py` — persistence round-trip
- `ai-story-maker/rhapsode/tests/test_api.py` — route wiring
- `ai-story-maker/rhapsode/tests/test_llm.py` — JSON extraction shape guards
- `ai-story-maker/rhapsode/harness/walk.py` — template-only walk, no model
- `ai-story-maker/rhapsode/harness/plan_batch.py` — validate prompt quality
- `ai-story-maker/rhapsode/harness/arc_batch.py` — validate plan + expand quality
- `ai-story-maker/rhapsode/harness/play.py` — full persistence test

### Steps

1. Define the invariants that should hold no matter what the model emits:
   - schema shape
   - grammar constraints
   - progression rules
   - scoping bounds
   - persistence round-trip
2. Write unit tests against fake fixtures or hand-crafted payloads.
3. Keep the fixtures in JSON so tests are deterministic and portable.
4. For prompt/model quality, write harness scripts that:
   - Run against a real backend
   - Report warnings and repair counts
   - Can be run before committing prompt or model changes

### Gotchas

- Do not assert on exact model wording in unit tests.
- Do test the boundaries: malformed grammar, truncated JSON, out-of-scope IDs,
  hostile inputs.
- A harness script should not gate CI; it is a pre-commit smell-check.

---

## Read a pinned registry from the orchestrator without duplicating it

### Pattern

When the orchestrator (`stack`) already owns a registry of pins, the dashboard
reads and parses that source rather than maintaining a second copy that could
drift.

### Reference implementation

- `ai-stack/stack-ui/services/nodes.py` — parses `CUSTOM_NODES` from `stack`
- `ai-stack/stack` — the `CUSTOM_NODES` bash array
- `ai-stack/stack-ui/services/stackctl.py` — labels parsed from `stack`

### Steps

1. Identify the orchestrator file that already owns the registry (e.g., the
   `stack` script).
2. Write a regex parser in the dashboard service that extracts the registry.
3. Report status against the parsed pins.
4. Delegate mutations back to the orchestrator command (`stack install comfyui`)
   rather than re-implementing clone/fetch/checkout in Python.

### Gotchas

- Parsing bash is brittle; return empty/missing status if the file format changes
  rather than guessing.
- Do not write the registry from the dashboard; two writers with different
  serialization rules will corrupt it.
- Keep the parser narrow: extract only the fields the UI actually needs.

---

## Build a ComfyUI workflow graph from parameters

### Pattern

Build a ComfyUI API-format graph in Python, dispatch by model type detected from
the checkpoint filename, and expose per-model defaults for sampler, scheduler,
steps, CFG, and latent size.

### Reference implementation

- `iguana_studio/comfyui-auto/workflows/text2img.py`
- `iguana_studio/comfyui-auto/workflows/img2img.py`
- `iguana_studio/comfyui-auto/workflows/flux.py`
- `iguana_studio/comfyui-auto/workflows/defaults.py`
- `companion/services/comfyui.py`
- `ai-story-maker/services/comfyui.py`

### Steps

1. Accept user parameters and merge with defaults.
2. Detect model type from filename (`is_flux()`, `is_sdxl()` in one home module).
3. Build a dict of `{"node_id": {"class_type": ..., "inputs": {...}}}`.
4. Keep node IDs stable or prefix them to avoid collisions.
5. Return the graph and any metadata the caller needs (e.g. which fields the UI
   should show).

### Gotchas

- FLUX needs `CLIPTextEncodeFlux`, `ModelSamplingFlux`, `EmptySD3LatentImage`,
  and `cfg=1.0` with guidance in the conditioning node.
- SDXL uses `CLIPTextEncodeSDXL` with dual `text_g`/`text_l`.
- SD 1.5 uses plain `CLIPTextEncode`.
- Outputs may appear under unexpected keys (`images` for video).

---

## Inject LoRAs into an existing ComfyUI workflow

### Pattern

After a checkpoint-based graph is built, splice a chain of `LoraLoader` nodes
between the checkpoint and every consumer of its MODEL and CLIP outputs. Leave
VAE consumers untouched.

### Reference implementation

- `iguana_studio/comfyui-auto/workflows/lora.py`
- `iguana_studio/comfyui-auto/workflows/text2img.py`
- `iguana_studio/comfyui-auto/workflows/img2img.py`

### Steps

1. Agree on a convention for the checkpoint output edges (e.g. `["1", 0]` for
   MODEL, `["1", 1]` for CLIP).
2. Build the base graph first.
3. Call `lora.apply()` to rewrite the graph:
   - Insert `LoraLoader` nodes with prefixed IDs (`lora_0`, `lora_1`, …).
   - Point each loader's MODEL/CLIP inputs at the previous loader (or checkpoint
     for the first).
   - Repoint every consumer that read `["1", 0]` / `["1", 1]` to the last
     loader's outputs.
4. Leave slot 2 (VAE) alone.

### Gotchas

- Apply the rewrite **before** merging the chain into the graph; otherwise the
  first loader's inputs get repointed at themselves.
- LoRA order matters; preserve it from the UI.
- Strength can be negative or >1; clamp only at the UI if you want.
- Missing LoRA files should be flagged in the UI but filtered from the payload.

---

## Get step-level progress from ComfyUI

### Pattern

Open ComfyUI's websocket *before* queueing the prompt, listen for `progress`
messages carrying `{value, max, prompt_id, node}`, and fall back to polling
`/history` if the websocket drops.

### Reference implementation

- `iguana_studio/comfyui-auto/client.py`
- `iguana_studio/comfyui-auto/server.py`
- `iguana_studio/comfyui-auto/static/index.html`

### Steps

1. Generate a `client_id` and open `ws://<comfyui>/ws?clientId=<id>`.
2. POST the workflow to `/prompt` with the same `client_id`.
3. Forward `progress` messages to the frontend through a callback or SSE.
4. Compute ETA from elapsed-per-completed-step; do not show ETA until at least
   two steps have been seen.
5. If the websocket fails before queueing, fall back to queue-and-poll; if it
   drops after queueing, keep polling `/history` for the same `prompt_id`.

### Gotchas

- The `client_id` must match between queue and websocket; otherwise progress is
  addressed to a different client.
- Connecting after queueing races the first messages and may miss short jobs.
- A dead socket must never re-queue; the render is still running server-side.
- ComfyUI throttles progress messages, so the first message may already be
  step 18; anchor the ETA on the time of the first *seen* step, not time zero.

---

## Proxy backend capability / inventory endpoints

### Pattern

When a backend already exposes its own capability inventory (e.g. ComfyUI's
`object_info`), proxy it through the frontend rather than maintaining a
duplicate list. This keeps the UI's picker in sync with the backend's actual
installed models/nodes.

### Reference implementation

- `iguana_studio/comfyui-auto/server.py` (`/checkpoints`, `/loras`)
- `ai-stack/stack-ui/services/nodes.py` (custom node registry parsed from `stack`)

### Steps

1. Identify the backend endpoint that lists the capability
   (e.g. `object_info/CheckpointLoaderSimple` for ComfyUI checkpoints).
2. Add a lightweight route in the frontend that fetches the backend endpoint,
   extracts the relevant enum/list, and returns it in a frontend-friendly shape.
3. Cache only briefly or not at all; the backend is the source of truth.
4. Handle backend-down gracefully (empty list + error message) so the UI can
   still render.

### Gotchas

- The backend inventory may be slow or unavailable at frontend boot time; do not
  block page load on it.
- Saved user choices may not yet exist in the freshly loaded list; restore them
  after the fetch rather than overwriting with an empty placeholder.
- A backend upgrade can change the inventory shape; parse defensively.

---

## Serve generated files with path traversal protection

### Pattern

User-generated files (images, videos, exports) need to be served and possibly
deleted through HTTP. Never trust the filename from the URL; strip directory
components and, for deletions, restrict to an explicit allowlist of media
suffixes.

### Reference implementation

- `iguana_studio/comfyui-auto/server.py` (`/outputs/{filename}`,
  `DELETE /outputs/{filename}`)
- `ai-stack/stack-ui/services/downloads.py` (basename validation)
- `ai-stack/stack-ui/services/inventory.py` (collection-key destinations)

### Steps

1. Use `Path(filename).name` (or equivalent basename extraction) on any user-supplied
   filename to discard `../` and absolute paths.
2. Resolve the basename against a single known directory (e.g. `OUTPUT_DIR`).
3. For read endpoints, return a 404 if the file does not exist.
4. For delete endpoints:
   - Require the suffix to be in an allowlist that matches what the gallery
     would list.
   - Verify `path.is_file()` before deleting.
   - Return the deleted name, not the raw input.
5. Keep the gallery lister and the delete endpoint using the same suffix set so
   they cannot disagree.

### Gotchas

- `Path(filename).name` is not enough if the directory itself is attacker-controlled;
   resolve against a fixed base directory and ensure the final path is still under it.
- Returning the raw input filename in success responses can leak path attempts.
- A symlink under the output directory could escape; if that is a concern, also
   call `path.resolve()` and verify it stays under the base.

---

## Generate Godot scenes from text prompts

### Pattern

Use the shared KoboldCPP backend with a GBNF grammar to turn a text prompt into
a structured JSON scene description, then hand that JSON to a host-side Godot
builder that emits `.tscn`, `.scn`, and `.pack` files.

### Reference implementation

- `docs/world-builder-architecture.md`
- `ai-story-maker/rhapsode/grammar.py` — GBNF generation patterns
- `ai-story-maker/rhapsode/llm.py` — native `/api/v1/generate` with grammar

### Steps

1. Accept a text prompt (from a user or from Rhapsode scene prose).
2. Build a system prompt that instructs the model to emit a hierarchical JSON
   node tree matching Godot's scene tree, including lighting, camera, player
   spawn, navigation, and collision shapes.
3. Generate a GBNF grammar that constrains output to valid JSON with only the
   supported object/primitive types and fields.
4. Call KoboldCPP native `/api/v1/generate` with the grammar and a fixed seed.
5. Parse the emitted JSON into Pydantic models.
6. If the JSON requests custom 3D models, call an external API (e.g., Meshy.ai)
   synchronously for the beta and place the downloaded models in the scene's
   asset folder.
7. Write the JSON to a watched `SCENE_INBOX` folder.
8. Have a host-side Godot 4 builder detect the file, create a project from a
   template, build the scene, and export `.tscn`, `.scn`, and `.pack`.
9. Serve or report the generated files.

### Gotchas

- Use the native KoboldCPP endpoint; grammar and reproducible seed are not
  available through the OpenAI-compatible path.
- Keep the scene small for the beta; larger zones are future work.
- Because the same KoboldCPP instance is shared with Rhapsode and Companion,
  requests are serialized through a single queue.
- Synchronous external model generation slows the whole pipeline; add async job
  polling only after the basic flow works.
- The Godot builder runs on the host for the beta, so file sharing between the
  container and the host must be carefully mounted.

---

## Ship a bootstrap installer repo with reference snapshots

### Pattern

A small public repo that contains an installer manifest plus static reference
copies of key orchestrator files and documentation. The installer reads the
manifest, clones the real orchestrator repo, overlays the reference snapshots,
clones frontends, and downloads a default model.

### Reference implementation

- `pantheon/install.conf` — bootstrap manifest
- `pantheon/refs/stack` — reference snapshot of `ai-stack/stack`
- `pantheon/refs/ai-stack-backends.service` — reference systemd unit
- `pantheon/refs/koboldcpp/Containerfile` — reference KoboldCPP image build
- `pantheon/refs/koboldcpp/start.sh` — reference KoboldCPP runtime launch
- `pantheon/refs/stack-ui/provenance.py` — reference provenance service
- `pantheon/refs/stack-ui/run-podman.sh` — reference dashboard launcher
- `pantheon/refs/user_guide/*.html` — shipped onboarding docs

### Steps

1. Create a JSON manifest with:
   - orchestrator repo URL + branch
   - frontend map (key → repo, branch/checkout)
   - default model filename, URL, size, sha256
2. Add a `refs/` directory containing trusted snapshots of the files the
   installer must lay down before the orchestrator can manage itself.
   - Include the orchestrator script, backend container/launcher files, and any
     dashboard files that are needed before `stack install` can run.
3. Keep snapshots in sync with the upstream repo; automate the refresh if possible.
4. Write an installer script that:
   - Parses the manifest
   - Clones the orchestrator repo at the declared branch
   - Copies reference snapshots into the cloned tree at their correct paths
     (note: some snapshots may deploy into subdirectories, e.g.
     `refs/stack-ui/provenance.py` → `stack-ui/services/provenance.py`)
   - Clones each configured frontend
   - Downloads and verifies the default model
5. Keep the repo free of runtime state, secrets, and large model files.

### Gotchas

- Empty `size`/`sha256` in the manifest prevent integrity checks and disk-space
  estimates; fill them before release.
- Inconsistent frontend keys (e.g., `branch` vs `checkout`) confuse the installer;
  normalize the schema or document every variant.
- Static reference copies can drift from the live upstream repo; add a CI check
  or a maintainer runbook step.
- Static HTML docs copied from another directory will diverge; generate them
  from a single source or add a sync script.
- Some snapshots deploy to a different path than where they live in the
  bootstrap repo; document the mapping explicitly.

---

## Build a no-build static HTML user guide

### Pattern

A set of hand-edited HTML pages sharing a single CSS file and a duplicated
navigation block. No server-side rendering or build step, no JavaScript
framework.

### Reference implementation

- `pantheon/refs/user_guide/index.html` — welcome/entry page
- `pantheon/refs/user_guide/nav.html` — canonical sidebar navigation block
- `pantheon/refs/user_guide/toc.html` — redirect page
- `pantheon/refs/user_guide/css/style.css` — shared stylesheet
- `pantheon/refs/user_guide/prerequisites.html` — host preparation
- `pantheon/refs/user_guide/installation.html` — stack install
- `pantheon/refs/user_guide/first-login.html` — admin password and users
- `pantheon/refs/user_guide/backends.html` — backend overview
- `pantheon/refs/user_guide/koboldcpp-models.html` — LLM model setup
- `pantheon/refs/user_guide/comfyui-models.html` — image model setup
- `pantheon/refs/user_guide/stack-commands.html` — CLI reference
- `pantheon/refs/user_guide/ai-ecosystem.html` — dashboard guide
- `pantheon/refs/user_guide/companion.html` — chat frontend guide
- `pantheon/refs/user_guide/rhapsode.html` — story frontend guide
- `pantheon/refs/user_guide/iguana-studio.html` — image frontend guide
- `pantheon/refs/user_guide/world-builder.html` (future) — VR scene frontend guide
- `pantheon/refs/user_guide/vram-and-gaming.html` — VRAM and gaming
- `pantheon/refs/user_guide/updating.html` — update procedures
- `pantheon/refs/user_guide/troubleshooting.html` — common fixes
- `pantheon/refs/user_guide/reference.html` — quick reference

### Steps

1. Create a common page template with:
   - `<aside>` for a sticky sidebar navigation
   - `<main>` for article content
   - `<footer>` for a minimal copyright/guide label
2. Write a shared CSS file using CSS custom properties for theming.
   - Support light/dark mode with `prefers-color-scheme`.
   - Provide a responsive breakpoint that stacks sidebar above content.
   - Define reusable callout classes (note, warning, Bazzite-specific, screenshot).
3. Copy the navigation block into every content page and mark the active page
   with a CSS class.
4. Keep a canonical `nav.html` copy so maintainers know what to paste.
5. Use relative `.html` links between pages.
6. Add screenshot placeholders as explicit `div` elements so they are not
   forgotten.
7. Organize pages into a first-time-user reading order:
   - prerequisites → install → first login → models → commands →
     dashboard → frontends → VRAM/gaming → updating → troubleshooting → reference.

### Gotchas

- Navigation is duplicated across pages; adding/removing a page means editing
   every page's sidebar. Consider a small static-site generator or a templating
   step before the page count grows.
- The `toc.html` redirect page should still link the stylesheet so it does not
   flash unstyled content.
- Callout colors must work in both light and dark modes; test both.
- Without a build step, there is no automatic link checking; add a CI step or
   manual checklist.
- If the same pages are also kept as working copies elsewhere (e.g.
  `docs/user_guide/`), pick one authoritative location or add a sync script to
  prevent silent divergence.

---

## Document OS-specific prerequisites and install quirks

### Pattern

Local AI stacks often need OS-level setup (NVIDIA drivers, container toolkit,
CDI, Podman socket) that differs between distributions. Capture per-OS commands
and any immutable-OS notes directly in the user guide so first-time users can
reach `./stack install` without leaving the docs.

### Reference implementation

- `pantheon/refs/user_guide/prerequisites.html` — Fedora/Ubuntu/Bazzite commands
- `pantheon/refs/user_guide/installation.html` — install flow and verification

### Steps

1. For each prerequisite, provide:
   - A verification command.
   - Installation commands for each supported distribution.
   - Special notes for immutable distributions (e.g., Bazzite).
2. Distinguish what the installer checks automatically from what the user must
   do manually first.
3. Include a summary checklist at the end of the prerequisites page.
4. Keep commands copy/pasteable; avoid prose-only instructions.

### Gotchas

- Distribution package names change between releases; pin major versions only
  when necessary (e.g., `nvidia-driver-550`).
- Immutable OS instructions must not suggest `dnf install`; use the correct
  layering tool (e.g., `rpm-ostree`) and note the required reboot.
- CDI generation paths and socket locations may differ; show the exact commands
  used by the stack.

---

## Decision log

| Decision | Where it lives | Rationale |
|---|---|---|
| `rhapsode/` is embedded, not a separate package | `ai-story-maker/rhapsode/` | Today only Rhapsode uses it; extracting adds repo overhead. |
| Two KoboldCPP clients | `services/kobold.py`, `rhapsode/llm.py` | OpenAI-compatible streaming and native grammar/seed are incompatible in one client. |
| Sessions = JSON, engine = SQLite | `main.py`, `rhapsode/store.py` | Low-volume JSON is simple; generations need a real table. |
| ComfyUI reached via host loopback | `services/comfyui.py`, `run-podman.sh` | ComfyUI binds host `0.0.0.0`/`127.0.0.1`, not `ai-net`. |
| ComfyUI reached by container DNS | `iguana_studio/comfyui-auto/run-podman.sh`, `server.py` | Iguana Studio joins `ai-net` and ComfyUI is on `ai-net`. |
| Frontend containers bind all interfaces | `ai-story-maker/Containerfile`, `companion/Containerfile`, `iguana_studio/comfyui-auto/Containerfile` | Frontends are expected to run on trusted local networks. |
| Custom-node deps baked into image | `comfyui/Containerfile` | Mutable `custom_nodes/` bind-mount cannot carry Python deps across recreation. |
| No-build vanilla JS SPA | `templates/index.html`, `static/js/app.js` | No build tooling to maintain for a local single-user app. |
| Engine router uses injected deps | `rhapsode/api.py` | Keeps engine portable and testable outside the host app. |
| Relationship system ported from Companion | `services/relationship.py` | Reuse a solved design rather than reinventing evolving NPC dynamics. |
| Memory summarizer on story path | `services/memory.py` | Keeps long adventures coherent without unbounded context growth. |
| Deterministic tests + LLM harness | `rhapsode/tests/`, `rhapsode/harness/` | Avoid flaky CI while still validating model-dependent behavior. |
| Single-slot workers for dashboard | `stack-ui/services/jobs.py`, `downloads.py` | Refuse confusing races; queues need persistence and cancellation semantics. |
| Read node pins from `stack` | `stack-ui/services/nodes.py` | Avoid a second copy that could disagree with the orchestrator. |
| Podman client only in dashboard | `stack-ui/Containerfile` | Prevent the dashboard from running containers itself. |
| Directory mount for podman socket | `stack-ui/run-podman.sh` | Socket inode changes on recreation; a file bind-mount pins a dead inode. |
| systemctl shim over D-Bus | `stack-ui/shim/systemctl` | Real `systemctl --user` cannot cross the user-namespace boundary. |
| `--userns=keep-id` for dashboard | `stack-ui/run-podman.sh` | D-Bus `EXTERNAL` auth must see the host uid. |
| Runtime HOME/XDG creation | `stack-ui/entrypoint.sh` | The runtime uid is not known at image build time. |
| Loopback-only dashboard | `stack-ui/run.py` | No auth; the app can stop services and write files. |
| Host/Origin guards + custom header | `stack-ui/server.py` | Defend the no-auth loopback service against confused-deputy browser attacks. |
| Multi-user auth with isolated libraries | `companion/services/auth.py`, `main.py` | The app publishes on all interfaces and hosts intimate/adult content. |
| Per-(character, persona) relationship + memory | `companion/services/relationship.py`, `services/memory.py` | A different persona is genuinely a different history. |
| Boundary note after history | `companion/services/prompt_builder.py` | Small models weight recent tokens more; keeps physical boundary visible. |
| User-turn-only vector index | `companion/services/embeddings.py` | Assistant replies duplicate signal and raise the median similarity. |
| Margin-gated recall | `companion/services/embeddings.py` | BGE absolute scores are not calibrated. |
| CLS-token embeddings / L2 norm | `companion/services/embeddings.py` | BGE is trained for CLS pooling; mean pooling silently degrades ranking. |
| Half-duplex hands-free audio | `companion/static/js/app.js` | Echo-ducking failed at speaker volume; full mute while TTS is simpler and reliable. |
| Browser voice input | `companion/static/js/app.js` | Keeps STT/VAD/wake-word logic out of the backend; server only transcribes. |
| Bake ML models into frontend image | `companion/Containerfile` | Self-contained runtime; no model downloads at startup. |
| No ML models baked into Iguana image | `iguana_studio/comfyui-auto/Containerfile` | Models live in the shared ComfyUI tree; keeps image small. |
| Classify into caller-supplied label set | `companion/services/expressions.py` | Avoids classifying into emotions a card has no sprite for. |
| Embed card spec in PNG tEXt chunks | `companion/services/card_io.py` | Portable, tool-compatible character-card format. |
| Prompt-first GUI with off-by-default modifiers | `iguana_studio/comfyui-auto/static/index.html` | Free-text subject should outrank canned modifiers. |
| Fixed prompt composition order | `iguana_studio/comfyui-auto/static/index.html` | Visual order of dropdowns does not reorder the prompt. |
| Single-source checkpoint type detection | `iguana_studio/comfyui-auto/workflows/defaults.py` | Backend and frontend must agree on base family. |
| LoRA rewrite after graph build | `iguana_studio/comfyui-auto/workflows/lora.py` | One function covers every checkpoint-based builder. |
| Websocket progress before queueing | `iguana_studio/comfyui-auto/client.py` | Avoids racing first messages and never re-queues on socket drop. |
| Virtualised gallery + floating menu | `iguana_studio/comfyui-auto/static/index.html` | Scroller clips overflow; virtualisation destroys tiles. |
| Bootstrap installer repo with reference snapshots | `pantheon/install.conf`, `pantheon/refs/` | Public entry point that seeds the orchestrator before it can self-manage |
| No-build static HTML user guide | `pantheon/refs/user_guide/*.html`, `pantheon/refs/user_guide/css/style.css` | Simple onboarding docs without a build step |
| Document OS-specific prerequisites in user guide | `pantheon/refs/user_guide/prerequisites.html` | First-time users need distro-specific commands in one place |
| World Builder registered in `ai-stack/stack` | `ai-stack/stack` (future) | Reuse existing orchestration instead of forking |
| Shared KoboldCPP backend for World Builder | `docs/world-builder-architecture.md` §4.1 | Avoids a second LLM container and VRAM handoff complexity on a 12 GB card |
| Synchronous Meshy calls in beta | `docs/world-builder-architecture.md` §4.2 | Prove the workflow before adding async job polling |
| Host-side Godot builder in beta | `docs/world-builder-architecture.md` §4.3 | Avoid containerizing Godot before the workflow is proven |

---

## Related docs

- `cross-repo-interaction-index.md` — file-level reverse index
- `ai-stack_architecture.md` — orchestration layer details
- `ai-story-maker_architecture.md` — Rhapsode details
- `companion_architecture.md` — Pantheon details
- `iguana_studio_architecture.md` — Iguana Studio details
- `pantheon_architecture.md` — bootstrap installer details
- `world-builder-architecture.md` — World Builder details
- `architecture_prompt.md` — template for per-repo architecture docs
