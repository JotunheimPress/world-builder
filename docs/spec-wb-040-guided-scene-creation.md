# WB-040 Spec — Guided Scene Generation (the interview upstream of the pipeline)

**Status:** spec, 2026-12-06 · **Design:** `docs/design-wb-040-guided-scene-creation.md` ·
**Issue:** world-builder#28 · **Prior art:** npc_maker `services/creator.py` + `models/schema.py`
(Interview / Aspect / AspectState — pattern ported, code not).

**Owner decisions (Bill, 2026-12-06)** — resolving the design note's open questions:

1. Aspect set ships as designed (D-2); it is data, so growing it later is cheap.
2. **No "brief" start in phase 1** — sources are pasted/uploaded mid-interview only.
3. **Save always stops for review first**; the review page's primary button is
   **Generate scene**, secondary **Save to definition file**.
4. The feature is named **Guided Scene Generation** (design's "Create with AI" is
   npc_maker's phrase; it does not carry over).

## 1. What this is

An AI-led interview that sits **upstream** of the existing generation pipeline: it
asks about one scene aspect at a time with suggested answers, records provenance for
every field, and compiles a scene prompt the user reviews before anything expensive
runs. Its output is the assembled prompt (which enters the *unchanged* pipeline —
extraction, solver, claims, Build) plus a structured draft of what was settled
(review artifact + saved definition). The interview itself never generates a scene (D-10).

## 2. Requirements

### R-1 — The scene kind (aspect list)

- **R-1.1** `SCENE_KIND` in `engine/creator.py`: ordered aspects, required first —
  `purpose` (what happens here), `size` (rough dimensions and shape), `mood`,
  `light` (sources and time of day), `objects` (notable furnishings); optional:
  `occupants`, `exits`, `materials` (era, materials, state of repair) — asked only
  after "Go deeper".
- **R-1.2** Shapes: `purpose`/`size`/`mood`/`light`/`materials` are `text`;
  `objects`/`occupants`/`exits` are `list` (short phrases). Per-aspect
  `label`/`hint` drive the question prompt; caps: 600 chars per text value or list
  item, 8 items per list.
- **R-1.3** The list is module-level **data** (the npc_maker Kind pattern): adding an
  aspect changes no prompt-building code beyond its label/hint interpolation.
- **R-1.4** Order, required flags, shapes, and caps are pinned by test.

### R-2 — Interview state (`models/interview.py`; models stays standalone)

- **R-2.1** Port the npc_maker provenance model: `Aspect`, `AspectState`
  (statuses `open | yours | ai | source | skipped`; `note` carries e.g. the source
  name), `InterviewTurn` (`role` ai|you, `text`, `options`, `aspect`, `at`),
  `InterviewSource` (`id`/`name`/`chars`/`notes` digest/`digested`), and `Interview`
  (`schema_version`, `id`, `kind="scene"`, `title`, status
  `asking | offered | saved`, `aspects`, `turns`, `sources`, `current`, `deeper`,
  `working`, timestamps). npc_maker's `generated`/`imported` statuses become `saved`
  — WB-040 stops at the definition file (D-10).
- **R-2.2** Both status vocabularies are closed, frozen by test.
- **R-2.3** State round-trips through `model_dump_json`/`model_validate_json`.

### R-3 — The interview engine (`engine/creator.py`)

- **R-3.1** `build_ask_prompt(state, aspect)`: system rules — reply with ONE JSON
  object `{"question": string, "options": [2-3 strings]}`, suggestions concrete and
  grounded in what is already settled, no prose outside the JSON — plus the draft
  values and the last `MAX_TURNS_SHOWN` turns.
- **R-3.2** `build_record_prompt(state, aspect, answer)`: the record contract —
  `{"set": {…}}` keyed by aspect keys, values in the aspect's shape; the call may
  settle side fields the answer clearly covers (same provenance rules).
- **R-3.3** Steps (sync, on `engine.llm.complete`): `ask` produces one AI turn for
  the current aspect; `record` applies one user action — `answer` | `decide`
  (You decide → `ai`) | `skip` | `deeper` | `generate`.
- **R-3.4** Every value from the record call is validated against its aspect's shape
  (length caps, list-item caps) before it is kept; on schema failure: one retry with
  the error appended, then `CreatorError`.
- **R-3.4a** (amendment, live e2e 2026-12-06): the asked aspect's value
  validates strictly (retry, then error); an invalid SIDE field from the
  record call is **dropped, not fatal** — the model overreaching on a side
  guess must not kill the user's answer. The record prompt forbids null/empty
  side values outright.
- **R-3.4b** (amendment, live e2e 2026-12-06): the record call settles
  **only the asked aspect**. Letting it settle side fields let the model
  invent whole aspects from a terse answer (one size answer produced mood,
  light and objects — the interview short-circuited). Multi-fill stays
  where it is grounded in a document: the source digest (R-3.7).
- **R-3.5** Provenance is total: an answer → `yours`; You decide → `ai`; skip →
  `skipped`; source fill → `source` (`note` = source name). No field is ever written
  without a status.
- **R-3.6** Advance rules: required aspects are asked in order; when all required are
  non-`open`, status → `offered` ("Generate now" / "Go deeper"); `deeper=True`
  unlocks the optional aspects. `generate` fills any still-`open` required aspect as
  `ai` before compiling (npc_maker's Generate-anytime rule).

- **R-3.7** `after_source(state, source)`: the digest's notes fill **open** aspects
  as `source` (READ_THEN_ASK — nothing is invented from a source), then returns the
  next action — a question about a gap, or the offer. It never leaves the interview
  waiting with nothing to press.
- **R-3.8** The `working` marker is set at step entry and cleared on completion; a
  failed step leaves the state byte-identical to before it (the pending turn is only
  recorded on success), so a closed page or a crash loses nothing.

### R-4 — Grammars (`engine/creator_grammar.py`)

- **R-4.1** Two **hand-written** GBNF texts, in the `engine/grammar.py` tradition:
  QUESTION (`{"question": string, "options": [string]{2,3}}`) and RECORD
  (`{"set": {1-8 members}}`, keys drawn from the fixed aspect-key set, value shape
  per aspect — string, or array of strings for list aspects).
- **R-4.2** KoboldCPP 1.111.2 traps baked in: one rule per line, camelCase rule
  names (no underscores), all structural characters quoted, bounded repetition
  everywhere; a `_prove()`-style regression guard runs once on first `get`.
- **R-4.3** `get_question_grammar()` / `get_record_grammar()`, cached.
- **R-4.4** `tests/test_wb040_grammar.py` mechanically binds the grammar text to the
  aspect list and the question/record models — no runtime schema-introspection
  generation exists (the WB-008 directive).

### R-5 — Compile (deterministic, no LLM)

- **R-5.1** `compile_prompt(state)`: one sentence-group per settled aspect, in
  aspect order, list aspects joined naturally; `skipped`/still-`open` aspects
  omitted. The result reads as a scene prompt a user could have typed.
- **R-5.2** `compile_intent(state)`: an `IntentOutput` **draft** — `style` from
  mood/light/materials words, `items` from the objects/occupants phrases (type =
  slugified phrase; count 1 unless the phrase states a number 2-12), `room` null.
  The draft is the review artifact and the saved record; **generation re-runs
  extraction from the prompt** (D-1: downstream unchanged) — injecting this draft
  into the solver is future work.
- **R-5.3** `dry_run(state)`: offline warnings only, no backend — required aspects
  still open, object phrases with no catalog match (against `catalog_api`'s
  types/aliases), stated counts outside 1-12, list items over cap.

### R-6 — Save to definition file (`userdata.py` + `engine/creator.py`)

- **R-6.1** `save_definition(project_dir, state, prompt, intent)`: writes
  `<project>/definitions/<title-slug>-<timestamp>.json` — snapshot convention,
  never overwrites — containing schema_version, title, the compiled prompt, the
  intent draft, per-aspect values **with provenance statuses**, source names,
  created_at. Returns the path.
- **R-6.2** Saved definitions appear in the project's artifact listing alongside the
  drawio/PNG artifacts (the lineage/history view reads the same folder set).
- **R-6.3** Nothing in the user data root is ever deleted by this feature.

### R-7 — BFF + UI

- **R-7.1** `appcode/bff/creator.py`: POST endpoints — `new` (per project+title),
  `ask`, `answer` (action + text), `source` (name + text), `edit` (hand edit of one
  aspect from the draft panel; it becomes `yours`), `save`. State persists at
  `<project>/interview.json` including the `working` marker. Steps are synchronous
  BFF calls, the `/api/generate` pattern.
- **R-7.2** LLM steps hold the same GPU lock the generation path holds — one heavy
  call at a time (WB-039 amendment discipline).
- **R-7.3** UI: a **Guided Scene Generation** control beside the prompt box (D-8;
  the direct prompt stays the quick path). The panel shows the transcript, the
  current question with its suggested-answer buttons, the action buttons (answer /
  You decide / Skip / Go deeper / Generate now), a source paste box, and the draft
  panel with a provenance badge per field. Generate now → the review page: every
  field with who decided it, the dry-run warnings, **Generate scene** (primary,
  existing generation flow) and **Save to definition file** (secondary).
- **R-7.4** A closed page never loses a step: server-side persistence plus the
  `working` marker; reopening resumes at `current`.
- **R-7.5** The direct prompt path is untouched: default view and behavior are
  unchanged when the interview is not used.

### R-7a — amendment (owner decision, browser pass 2026-12-06)

The owner redefined the entry experience after seeing it live: **Guided
Scene Generation is the landing screen** (the Scene screen becomes the
results view, reached after generation). The free-text prompt box is
**dropped** — generation is entered only through the interview's review
page, whose compiled prompt goes straight into the existing pipeline.
`interpretation` and `seed` moved beside the Title on the landing screen;
the toolbar Generate button and the "Guided Scene Generation" entry button
are gone with them. This supersedes R-7.3's "control beside the prompt box"
and R-7.5's "direct prompt path untouched" (design D-8's quick-path framing
no longer holds; the interview IS the path).

### R-8 — Transport discipline

- **R-8.1** Ask/record calls use `engine.llm.complete` with the step's grammar,
  ChatML wrap, `max_length` 600 (ask) / 800 (record) — npc_maker's measured
  budgets; every call appends its `Generation` record to the interview
  (`stage="ask" | "record"`) for diagnostics.
- **R-3.3a / R-8.1a** (amendment, live e2e 2026-12-06): `ask` gets the same
  single retry round as `record` (error appended, then `CreatorError`), and
  the ask budget is raised 600 → 900: title-grounded questions with three
  verbose suggestions truncated at 600 (npc_maker's measured figure) and a
  truncated reply is an unparseable prefix, not a question.
- **R-8.2** `CreatorError` messages are user-presentable; the UI shows the message
  and the interview stays usable — retry the step.
- **R-8.3** Prompt versions `wb040-ask-1` / `wb040-record-1`.

### R-7b — amendment (owner decisions, browser pass 2026-12-07)

- **Discovery:** every cold load of the create screen lists in-progress
  interviews across the user root (BFF `pending()`: status `asking` or
  `offered`, with title / progress / last-touched) behind a Resume button —
  a refresh can never again hide a live draft.
- **Start over** is available at every step (question panel, offer panel,
  review page, resume card): discarding **archives** the state file as
  `interview-<timestamp>.json` in the project folder — never deleted
  (R-6.3) — and starts a fresh interview with the same title. The archived
  files are what the planned History-page File Explorer will list (the
  owner's deferred home for saved/discarded interviews).

### R-7.4a — amendment (live pass, 2026-12-07)

The `working` marker is **advisory**; the step lock is authoritative. A
stored marker without a held lock is stale (a local action such as Skip or
Go deeper once persisted one, deadlocking the interview with an
"already running" retry loop) and is overwritten by the next step, not
obeyed. Local engine steps leave no marker behind, and the UI halts its
auto-fetch chain after an error until the user acts again — a persistent
failure degrades to one toast, never a storm.

### R-7c — amendment (owner decisions, browser pass 2026-12-07)

- **The review prompt is editable** — the box is the final draft: the
  edited text is what *Generate scene* sends and what *Save to definition
  file* records (BFF `save(project, prompt)`).
- **Review layout**: buttons directly under the prompt box; the button
  explanations as a bulleted list below them; catalog warnings last.
- **Back to the interview** appears only while aspects remain open (it
  leads to Go deeper); when everything is settled it is hidden — there is
  nothing for it to return to.
- **Progress line** during the interview: a percentage over the full
  available set (5 Standard + 3 Go deeper = 8), with the break kept
  visible — `Progress: 62% (5 of 8) | Standard 5/5 | Go deeper 0/3`.
  The labels payload now carries each aspect's `required` flag.

### R-7d — amendment (live pass, 2026-12-07)

A **saved** interview must not vanish from the UI. The cold-load card has
a **Completed** section (BFF `pending()` now splits `interviews` — asking/
offered — from `completed` — saved, with the newest definition file's
path). Each completed row offers **Generate from definition** (BFF
`definition_prompt`: the newest definition's prompt goes straight into the
existing pipeline) and **Reopen interview** (BFF `reopen`: status `saved`
routes back to `offered`, values intact, for further iteration).

## 3. Validation

- **`tests/test_wb040_creator.py`** (offline; fake `complete()`, the
  test_intent_solver pattern): happy-path interview to review with per-action
  provenance assertions; skip / decide / deeper / generate-anytime; `after_source`
  fills + the never-idle rule; record-schema retry-then-error; `working`-marker
  crash recovery (state unchanged, marker cleared); compile tests (prompt contains
  each settled aspect in order; intent draft shape; dry-run warnings).
- **`tests/test_wb040_grammar.py`**: trap guard + mechanical binding (R-4.4).
- **`tests/e2e_wb040.py`** (manual, live backend): one real interview end-to-end.

## 4. Out of scope

Brief-flow start (sources at interview open); interviews that edit an existing
scene; image/portrait generation inside the interview (WB-039 owns images);
multi-scene conversations; injecting the draft intent directly into the solver;
occupant generation beyond naming them in the intent.
