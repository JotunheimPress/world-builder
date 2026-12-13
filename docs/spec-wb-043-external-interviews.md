# WB-043 Spec — External interviews over `/api/v1`

Design: `design-wb-043-external-interviews.md` (owner-approved 2026-12-09;
SSE confirmed 2026-12-12; the batch profile stays deferred). The guided
scene interview becomes an `/api/v1` resource any client can walk —
Mythwarden presents OUR questions, collects answers, and gets the scene —
using the npc_maker interview-API dialect (`/next`, `/answer`, SSE).

## R-1 — Interview resource

- **R-1.1** — `POST /api/v1/interviews` `{title}` → **201**
  `{id, state, labels}`. `id` is the draft id (`i-<hex>`). The state is
  `creator.new_interview(title)`'s model dump; `labels` is SCENE_KIND's
  aspect key → label/shape/required table.
- **R-1.2** — `GET /api/v1/interviews/{id}` → `{id, state, labels}` —
  aspects with statuses/provenance, `current`, `status`, `working`.
  Unknown id → `not-found`.
- **R-1.3** — `DELETE /api/v1/interviews/{id}` → **204**; removes the
  draft folder. Unknown id → `not-found`.

## R-2 — Model-step verbs (SSE)

- **R-2.1** — `POST /api/v1/interviews/{id}/next` →
  `text/event-stream`, events `data: {"type": ...}` lines in the
  BFF/bff.generate dialect: `start` (`{kind: "ask"}`), `tick`
  (`{elapsed}` every ~10 s), terminal `result` (`{state, labels}`) or
  `error` (`{error, elapsed?}`).
- **R-2.2** — `POST …/{id}/answer` `{text, action}` with
  `action ∈ {answer, you-decide, skip}` → the same stream; maps to
  `creator.answer` / `creator.decide` / `creator.skip`.
- **R-2.3** — `POST …/{id}/deeper` → `creator.go_deeper`, same stream.
- **R-2.4** — every model step holds the process-wide GPU turn
  (`engine.gpu`) and runs the sync creator call on the executor; ticks
  keep the stream alive (pytincture's 30 s idle cap is a page concern,
  but long polls need the heartbeat anyway).

## R-3 — Hand edit

- **R-3.1** — `PUT …/{id}/aspects/{key}` `{text}` →
  `creator.edit(state, key, value)` (provenance `yours`); answers
  `{id, state, labels}`. Unknown aspect key → `invalid-request`.

## R-4 — Finalize → a WB-042 generation

- **R-4.1** — `POST …/{id}/generate` is **SSE** (npc_maker's `/generate`
  semantics: filling open aspects is a model step): it runs
  `creator.fill_open` (provenance `ai`) under the GPU turn, compiles the
  prompt and intent (deterministic: `creator.compile_prompt` /
  `compile_intent`), mints the project dir by the interview's title,
  **moves the draft state** into `<project>/interview.json`, saves the
  definition (A-2: the definition snapshot rides the generation's done
  report), then submits a **normal WB-042 generation job** with the
  compiled prompt. The terminal event carries
  `{generation_id, project_id, definition, state}`; the client then polls
  `GET /generations/{id}` like any other job. Validation (unknown id,
  already-finalized) happens BEFORE the stream opens — a problem+json
  answer, never a mid-stream error.
- **R-4.2** — required aspects still open → `creator.fill_open` first
  (provenance `ai`), npc_maker's `/generate` semantics; a `you-decide`
  answer on every aspect has the same effect.
- **R-4.3** — finalize **adopts** the draft into the project folder and
  deletes it: the interview id ceases to exist, and further calls on it
  answer `not-found` (the client already holds the terminal event with
  `generation_id`/`project_id`). A `saved`-state draft (defensive) answers
  `refused` on the step verbs; the check runs before the stream opens
  (problem+json, never a mid-stream error).

## R-5 — The drafts area

- **R-5.1** — interview state lives at
  `<user root>/world-builder/drafts/<id>/interview.json` (R-5/D-4: there
  is no project folder until finalize).
- **R-5.2** — finalize **moves** the state file into the project folder
  (the page's own creator flow then finds it: one truth).

## R-6 — Auth, rules, contract

- **R-6.1** — every interview route: the `token` rule in `RULES` (walk
  test extended).
- **R-6.2** — the OpenAPI document is regenerated and its drift test
  covers the new routes; error types stay in the problem+json contract.

## R-7 — One code path

- **R-7.1** — every verb calls `engine.creator` directly — the same
  functions and state file the page's BFF uses (D-2). No second interview
  implementation exists.

## R-8 — Tests

- **R-8.1** — the full walk, offline, fake model: start → next (ask) →
  answer×N (record) → edit → deeper → generate (finalize) → the
  generation job accepted; SSE event sequence asserted (`start`, ≥1
  `result`/`error` terminal).
- **R-8.2** — unknown interview id → 404 on every verb; bad action →
  `invalid-request`.
- **R-8.3** — finalize produces a definition file in the project folder
  and the draft folder is gone.
- **R-8.4** — rules walk + OpenAPI drift stay green with the new routes.
