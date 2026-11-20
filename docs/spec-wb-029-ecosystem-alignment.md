# Spec — WB-029: Ecosystem Alignment (frontend.json, container stack, legacy cleanup)

Source: [#16](https://github.com/JotunheimPress/world-builder/issues/16), from the
2026-11-19 submodule sync review. Design note: the issue body + this spec. Brian's
side reviews on the issue; slices 3–5 (wb.py split, `@bff_stream`, Fortuna spike)
get their own specs before code.

## Background

ai-stack no longer registers frontends in the `stack` registry: any sibling repo
with a `frontend.json` at its root is discovered by `stack frontends` and the AI
Ecosystem dashboard. World Builder ships none, and its container tooling
(`Containerfile`, `compose.yaml`, `run-podman.sh`, `main.py`, `run.py`) is a
stale fork of Rhapsode (ai-story-maker): wrong image/container names, wrong
volume mounts, a `main.py` that imports modules this repo does not have
(`services/kobold`, `rhapsode.api`), and a `CMD` that runs it. The container
path cannot have worked since the fork; WB is only ever run as
`python service.py` on the host.

## Slice 1 — frontend.json + port (R-1…R-3)

- **R-1** A `frontend.json` exists at the repo root with the shape
  `{repo, brand, description, port, health, container, start, icon}`,
  mirroring iguana_studio's. Port is **7866** (7865 is npc_maker's; 7860 is
  Rhapsode's).
- **R-2** `stack frontends` (and the dashboard's Frontends workspace) lists
  World Builder when the repo sits in the ecosystem root. Health URL
  `http://localhost:7866/api/health` returns ok when the service runs.
- **R-3** The host-side default port is 7866 everywhere user-facing:
  `run-podman.sh` (default + usage + publish), `compose.yaml`. The container
  keeps listening on 7860 internally (publish `7866:7860`); nothing in-engine
  changes (dev mode stays `WB_HOST`/`WB_PORT`, default 127.0.0.1:5015).

## Slice 2 — container stack fix + legacy deletion (R-4…R-9)

- **R-4** `Containerfile` builds World Builder: labels say World Builder; it
  copies `service.py`, `run.py`, `appcode/` (incl. the wapyt browser wheel),
  `engine/`, `models/`, `godot_builder/`, `requirements.txt`; creates
  `/app/data`; `ENV KOBOLD_URL=http://koboldcpp:5001`; `EXPOSE 7860`;
  `HEALTHCHECK` hits `/api/health`; `CMD` runs
  `uvicorn service:app --host 0.0.0.0 --port 7860`.
- **R-5** `run-podman.sh` is World Builder's: image `localhost/world-builder`,
  container `world-builder`, host port default 7866, mounts the whole
  `data/` tree (`data:/app/data`), same ai-net / host-network fallback with
  `KOBOLD_URL=http://koboldcpp:5001`, messaging says World Builder.
- **R-6** `compose.yaml` is World Builder's: service `world-builder`, image
  `localhost/world-builder:latest`, `7866:7860`, ai-net, `KOBOLD_URL`
  override, healthcheck `/api/health`.
- **R-7** `run.py` is the dev launcher: `uvicorn service:app` with reload,
  port from `WB_PORT` (default 5015), reload dirs `appcode engine models
  godot_builder`.
- **R-8** `requirements.txt` matches reality: `pytincture`, `wapyt`,
  `fastapi`, `uvicorn[standard]`, `httpx`, `pydantic`, `python-multipart`.
  jinja2 / aiofiles drop (not installed, not used). Server-side wapyt is
  0.2.0 here vs Brian's 0.3.1 — upgrading is a separate deliberate change
  (frontend wheel is 99.99.99 dev), not part of this slice.
- **R-9** The Rhapsode fork artifacts are deleted: `main.py`,
  `templates/index.html`, `static/css/`, `static/js/`.
  **`templates/godot_project/` is kept** — it is the Godot player-rig
  template referenced by spec-wb-010/wb-020.

## Slice 3 — wb.py split + ui/common + themes (R-10…R-13)

- **R-10** Shared helpers live in `appcode/ui/common.py` (`spawn`, `get_el`);
  wb.py imports them by *name* (`from ui.common import spawn, get_el`) —
  the stack-ui convention. No `__init__.py` (stack-ui's `ui/` is a namespace
  package; pyodide resolves it).
- **R-11** `PlanView` moves verbatim to `appcode/ui/plan_view.py`. This
  **re-vises spec-wb-026 D-4**: the 2026-11-18 revert ("sibling imports fail
  in the browser") is contradicted by pytincture 1.0.0's mechanics, verified
  in source on 2026-11-19: the archive builder follows absolute imports from
  the entry module (`_analyze_local_python_module`), writes entries flat
  relative to `appcode/`, and the browser runtime does
  `sys.path.insert(0, '/')` before `import <entrypoint>` — the exact pattern
  stack-ui runs in production (`appcode/ui/*`, no `__init__.py`). The earlier
  failure was most likely a stale archive cache. Gate: the split ships only
  after the served `appcode.pyt` is inspected (sibling modules present) AND
  a live browser check passes; a failure reverts D-4 again.
- **R-12** Colour themes arrive as `appcode/ui/themes.py` +
  `appcode/static/wb.css` (Whimsy-named palettes, `data-sutheme` on `<html>`,
  swatch picker), mirroring stack-ui. Existing inline styles keep precedence;
  the theme also remaps wapyt's `--wapyt-*` tokens at
  `[data-sutheme]` specificity (stack-ui's bridge — without it every dark
  colourway renders wapyt's stock dark palette). Service mounts
  `appcode/static` with the no-cache revalidation middleware.
- **R-13** No behavior change beyond the theme picker: same layout, same
  flows, all suites green.

## Slice 4 — @bff_stream generation progress (R-14…R-17)

Contract verified against pytincture 1.0.0 (in source + two production apps):
- Server: `@backend_for_frontend` class; `@bff_stream()` decorates an
  **async generator** yielding dicts. pytincture re-executes the module per
  call (hold nothing between calls).
- Packaging: `has_bff_export_class` makes the archive walk **stop** at a BFF
  module — the module ships as the browser proxy, and its method-local
  server imports (`import engine.*`) never expand the browser graph
  (`browser_packages.py:382`). This is how npc_maker's `import main` works.
- Client: `Generate().run(...)` then `async for ev in stream` — the exact
  pattern npc_maker (`Chat().send`) and iguana (`Studio().follow`) run in
  production.
- Caps: `bff_stream_max_seconds=300`, `bff_stream_idle_timeout_seconds=30`.
  A 30–60 s silent LLM call would trip the idle cap ⇒ the stream yields a
  heartbeat `tick` every 10 s (which also drives the real elapsed-seconds
  display, replacing the fake ticker).

- **R-14** `engine.scene_pipeline.generate_scene` accepts an optional
  `on_progress` callback (keyword-only, default `None`, guarded — a missing
  or throwing callback can never affect generation). It fires at pass
  boundaries on both paths (intent: rules → intent call → parsed → solver →
  validated; v1: attempt 1/2 → repair 2/2 → validated). Existing call sites
  and all current tests pass unchanged.
- **R-15** Payload assembly moves from `service.py` into
  `appcode/scenestate.py` (plain server module, per the pytincture rule
  "long-lived state stays in plain modules"): `build_payload(result, prompt)`
  (catalog apply + resolved map + generation meta + `record_last`) shared by
  the `/api/generate` route and the BFF, so both paths return identical
  shapes. `/api/generate` and `/api/scene/last` keep working unchanged.
- **R-16** `appcode/bff/generate.py`: `Generate.run(prompt, seed)` —
  `@bff_stream()` async generator. Runs `generate_scene` in an executor with
  a thread-safe progress callback; yields `start`, `progress`, `tick`,
  then one terminal `result` (the full `/api/generate` payload) or `error`.
  Never leaks engine imports into the archive (verified by inspection).
- **R-17** `wb.py` consumes the stream: genstatus shows real pass progress
  and live elapsed seconds; scene render / notes flash / busy-lock semantics
  are unchanged. The fake ticker goes away. `Generate` is disabled while
  KoboldCPP is down exactly as before.

## Slice 5 — Fortuna second-opinion spike (R-18…R-20)

Contract verified from `ai-stack/fortuna/server.py` (2026-11-19 pull):
`POST /v1/systemone` with `{"state": "<text>", "questions": {"<id>":
{"type": "noul|choice|score", "instructions": str, "criteria": …}}}` →
`200 {"model": …, "answers": {"<id>": …}}`; `GET /health` → 200 only when
the model is loaded. Host: `http://127.0.0.1:8009` (router-published;
`http://fortuna:8009` on ai-net). Stdlib adapter, one llama-server slot.

- **R-18** `engine/fortuna_review.py`: `FortunaClient` (httpx, engine
  convention) with `health()` and `ask(state, questions)`; every failure
  mode (unreachable, 5xx, bad body, timeout) returns `None`/`ok=False` —
  never raises into the caller.
- **R-19** The question set is **hand-written, fixed, and subject-gated**:
  `scene_questions(scene)` includes a question only when its subjects exist
  (fireplace+door → wall-conflict question; N tables + floor area →
  crowding question; no windows → dark-room question; always → plausibility
  `score`). `scene_state(scene)` renders compact prose facts. No runtime
  schema/grammar generation — mirrors the WB-027 grammar discipline.
- **R-20** `review_scene(scene)` returns opinions or a skip reason; wired as
  `POST /api/scene/second-opinion` and a "2nd opinion" toolbar action that
  flashes the verdicts. Fortuna down ⇒ one flash line "Fortuna unavailable —
  second opinion skipped"; generation and review are never blocked or
  delayed beyond the client timeout (8 s ask, 3 s health).

## Acceptance




- `python -m py_compile` on touched Python; service imports and boots
  (`WB_PORT=<scratch>` + `curl /api/health`).
- `jq . frontend.json` parses; `python -c` load mirrors `stack`'s
  `load_frontends` field checks.
- Full test suite green; no test referenced the deleted files.
- (Deferred to first real `podman build` — needs the base image pull; not
  gated on this slice.)

## Slices 3–5 — design notes (spec before code, per cycle)

- **Slice 3 (wb.py split + ui/common + themes).** Port Brian's stack-ui shape:
  `appcode/ui/common.py` (Listeners, Stream, attr, by_id, spawn, toast,
  fmt_bytes …), `appcode/ui/themes.py` (Whimsy-named palettes as CSS vars via
  `<html data-sutheme>`, shared with wapyt widgets), and split wb.py (1258
  lines) into screen modules behind the existing `wb.py` entry. Constraint:
  no behavior change; hash-routed screens already exist. Estimate: largest
  slice, needs its own spec + staged commits.
- **Slice 4 (@bff_stream).** Stream scene_pipeline passes (intent → rules →
  solver → catalog) to the page as they complete, replacing poll/until-done.
  Needs pytincture's `@bff_stream` contract verified against the local
  pytincture 1.0.0 (cheatsheet) and stream-limit handling for long generations.
- **Slice 5 (Fortuna spike).** Optional second reviewer for WB-025 passes:
  POST typed questions to `http://fortuna:8009/v1/systemone` (ai-net name;
  host loopback 127.0.0.1:8009), graceful absence (Fortuna down ⇒ skip pass,
  never block generation). Typed schema mirrors intent grammar discipline:
  hand-written, unit-tested, no runtime generation.


---

## Amendment (2026-11-19, port 7866 → 7867)

`stack frontends --json` flagged a collision: **narrative_engine's
frontend.json also claims 7866** (Rhapsode moved there when it was split out
of ai-story-maker — the old registry's 7860 was stale). World Builder moves
to **7867**, and the DEV default moves with it: `WB_PORT` now defaults to
7867 (was 5015) so a running dev instance is what the dashboard's port
probe sees — `stack status --json` reports each frontend's `up` by probing
its registered port, and the UI banner derives the origin from
`js.location.host` instead of a hardcoded port. Applies to: frontend.json,
run-podman.sh, compose.yaml, service.py, run.py.


## Amendment 2 (2026-11-20, port 7867 → 7880)

The wiki (frontends.md) shows Brian's box assigns 7867 to
companion-assistant (Cantinero) — port collisions across machines are real,
and port-assignment routing for frontends is planned but not landed yet.
World Builder moves to **7880**, well clear of Brian's current 786x block,
until centralized assignment replaces hand-picked ports. Same surfaces as
Amendment 1: frontend.json, run-podman.sh, compose.yaml, and the dev default
(`WB_PORT`, was 5015 → 7867 → 7880).
