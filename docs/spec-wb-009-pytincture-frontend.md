# WB-009 Spec — pytincture + wapyt beta frontend ("prompt → scene" UI)

> Status: **DRAFT — awaiting review** (2026-11-11). Approved decisions in §11
> become binding and this header flips to approved. Canonical spec for WB-009;
> mirrored to the jp-parent Issues surface after approval.
>
> Cycle position: design = `docs/world-builder-architecture.md` §2 + WB-017
> review note; this document is the scope/spec stage; implementation starts
> only after §11 is closed.

## 1. Purpose

Deliver the first real World Builder UI: a browser page where a user types a
scene description, the server runs the WB-008 pipeline
(`services/scene_pipeline.generate_scene`) against the shared KoboldCPP
backend, and the resulting scene JSON is displayed for inspection. This
replaces `argv[1]`-driven test-harness usage with the product's actual
interface, and establishes the `appcode/` + `service.py` skeleton that
WB-010 (Godot builder triggers), WB-012 (`stack` registration), and WB-019
(edit-instruction box) all extend.

## 2. References (binding)

- WB-017 note: `world-builder/docs/pytincture-wapyt-review.md` — patterns 1–5
  and the trap list are **normative** for this spec.
- Canonical template: `ai-stack/stack-ui/service.py` (route ordering, BFF
  conventions, env-var naming, static-mount pattern).
- Pipeline contract: `world-builder/docs/spec-wb-008-prompt-to-scene-json.md`
  §8 (SceneResult / SceneGenError), §9 acceptance.
- Auth/network: `docs/world-builder-architecture.md` §6 (single-user beta,
  same-origin JSON writes enforced by pytincture).

## 3. Architecture

### 3.1 Repo layout (additions)

```
world-builder/
  service.py              # ASGI entrypoint (stack-ui pattern)
  appcode/
    wb.py                 # browser app: UI declaration + event wiring
    ui/                   # browser-side helpers (name-style imports only)
  engine/                 # RENAMED from services/ — see D-3
    scene_pipeline.py, llm.py, grammar.py, prompt_builder.py, budget.py
  tests/                  # unchanged; imports updated to engine.*
```

### 3.2 Server routes (all plain routes mounted BEFORE `create_app`'s pytincture routes)

| Route | Method | Purpose |
|---|---|---|
| `/api/health` | GET | liveness + KoboldCPP reachability probe (WB-020 state) |
| `/api/scene/generate` | POST | JSON `{prompt}` → full `SceneResult` (scene + generation metadata + repaired flag); **same-origin JSON enforced** (pytincture baseline, WB-005) |
| `/static/*` | — | stylesheet/mount per stack-ui pattern |

No BFF-policy endpoints in beta (D-2): generation mutates no server state.
BFF machinery arrives with file writes (scene save/export, WB-010 handoff).

### 3.3 Server identity

- `WB_PORT` (default **5015**; KoboldCPP=5001, ComfyUI=8188, stack-ui=7863)
- `WB_HOST` (default **127.0.0.1** loopback for beta per WB-005; the
  LAN-aware Host check is a later hardening task, not beta)

## 4. Frontend (appcode/wb.py)

Single-page, single-window beta using only verified wapyt widgets:

| Region | Widget | Content |
|---|---|---|
| Header | layout + message | app title; backend state banner |
| Input | form (textarea) + button | scene prompt; **Generate** button |
| Progress | progressbar | indeterminate during generation (30–90 s) |
| Scene summary | message lines | name, description, room size, spawn, object/light counts |
| Objects | datatable | id, name, kind, primitive/prompt, position, collision |
| Lights | datatable | id, kind, position, energy, color |
| Raw JSON | modal or collapsible cardpanel | pretty-printed full scene JSON |

Behavioral requirements:

- **R-1** Generate disabled while a request is in flight; duplicate submits
  rejected client-side (the KoboldCPP queue serializes server-side anyway).
- **R-2** `SceneGenError` renders the pipeline's message verbatim (it already
  carries attempt history), in an error banner, without losing the prompt.
- **R-3** WB-020 offline state: on load and on failure, `/api/health` decides
  the banner text: "AI backend offline — GPU may be in game mode. Start it
  with `./stack koboldcpp`." The Generate button stays visible but disabled
  while unreachable. The UI never starts/restarts backends (WB-020 rule).
- **R-4** The scene JSON shown is the *validated* model dump (what WB-010
  will consume), not the raw LLM text.
- **R-5** `appcode/` uses name-style imports only; no module imports.

## 5. Backend bridge

- `/api/scene/generate` calls `engine.scene_pipeline.generate_scene(prompt)`
  with `base_url` from `KOBOLD_URL` (default `http://127.0.0.1:5001`),
  passing through `SceneResult` (scene model dump + per-generation
  seed/grammar-hash/latency metadata + `repaired`).
- Request timeout: none server-side (KoboldCPP owns generation time);
  the route returns when the pipeline returns. Client `fetch` has no
  artificial timeout. Beta accepts a 90 s worst case.

## 6. Run instructions (host-side beta; containerization is WB-012)

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install pytincture==1.0.0 ~/jotunheimPress/lib/wheels/server/wapyt-0.2.0-py3-none-any.whl
pip install fastapi uvicorn pydantic
python service.py          # http://127.0.0.1:5015
```

The browser fetches the wapyt dev wheel per pytincture's packager — for
host-side dev the `99.99.99` wheel must be reachable in `appcode/` (copied,
git-ignored, per the stack-ui `.gitignore` convention).

## 7. Out of beta scope (explicit)

3D editor panel (deferred widget/canvas decision, WB-002/WB-021), scene
save-to-disk and export, Meshy model execution (custom_model objects display
their `meshy_prompt` only), Rhapsode integration, edit-instruction box
(WB-019), multi-scene history, auth.

## 8. Acceptance criteria

- **A-1** `GET /api/health` returns KoboldCPP reachability truthfully in all
  three states (up / stopped / GPU-in-game-mode) — smoke-tested after every
  route reorder (WB-017 trap).
- **A-2** Live e2e: the tavern prompt entered in the browser UI produces the
  validated scene rendered in all four viewer regions within ~90 s.
- **A-3** Stopped-backend run shows the R-3 banner and disabled Generate; the
  UI recovers without reload when the backend returns.
- **A-4** Grammar/schema invariant: every scene rendered by the UI passes
  `SceneDescription.model_validate` (structural, since R-4 guarantees it).
- **A-5** `/api/health` still answers after the pytincture catch-all is
  mounted (catch-all shadowing regression check).

## 9. Test plan

Unit: route handlers with mocked pipeline (offline, no GPU); health probe
against a stub URL. Live: A-2/A-3/A-5 against the running stack. Reuse
`tests/e2e_wb008.py`'s two fixture prompts as UI test prompts.

## 10. Risks

- pytincture requires Python ≥3.13 — host venv pinned in §6; Bazzite system
  python must not be assumed.
- Long synchronous POST holds a browser connection ~90 s — acceptable in
  beta; SSE (stack-ui's action-stream pattern) is the known upgrade when
  WB-019 adds iterative editing.
- Two `services`-named packages would collide under pytincture's appcode
  loading — resolved by D-3's rename.

## 11. Decisions (review closes here)

- **D-1 — Beta is single-window prompt→viewer, no 3D panel.** The
  widget/canvas decision for the editor stays deferred (WB-002/WB-021).
- **D-2 — Plain POST route, no BFF machinery in beta** (generation mutates
  no server state; BFF arrives with file writes). Same-origin JSON POST is
  still enforced — the guarantee is the framework's, per WB-005.
- **D-3 — Rename `services/` → `engine/`** so appcode's BFF package and the
  generation engine can never shadow each other under pytincture's loader
  (the collision stack-ui solved by having only one `services`). Touches the
  WB-008 modules and tests; no behavior change; spec-wb-008 §refs amended.
- **D-4 — Port 5015, loopback bind default** (`WB_PORT`/`WB_HOST` envs).
- **D-5 — Viewer is datatables + raw-JSON modal**, from the verified wapyt
  widget list (datatable, form, progressbar, message, modal, layout); the
  tree widget is noted as a WB-021 candidate for the object hierarchy.
