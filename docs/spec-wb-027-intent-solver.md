# WB-027 Phase 2 — Two-Stage Generation: Intent Call + Solver

**Status:** spec (2026-11-19; implements
`docs/design-wb-027-placement-memory.md` Phase 2, issues #12/#13)
**Scope:** the one-shot "write the whole scene JSON" call becomes
**intent + solve**: the model says *what is in the room and roughly where*
(a few hundred tokens, no coordinates); code places everything from the
rule records. Slice 1 of Phase 2 — the pipeline, intent grammar, and
solver core. Out of scope here: dress-stage LLM naming (slice 2),
archetype recall/learning (Phase 5), world profile (Phase 3).

## Decisions

- **D-1 — Behind a setting, v1 stays default** (design D-2). The two-stage
  path activates via `WB_INTENT_MODE=1` (env, read at call time — no
  restart dance for A/B runs). The v1 one-shot path is untouched and
  remains the default until Phase 2 wins the WB-018 measurement.
- **D-2 — Intent grammar is hand-written** (clinerules Grammar Files
  directive): `engine/intent_grammar.py`, camelCase rule names (no
  underscores — KoboldCPP 1.111.2 trap), all structural characters quoted,
  bounded repetition; binding to the intent Pydantic model enforced by a
  mechanical test, never runtime generation.
- **D-3 — Associations are computed by code.** The 2026-11-19 live runs
  showed association emission is unreliable (7/17 v10, 0/24 v11). The
  solver *creates* `parent_id`/`association` links from `count_per`
  relations and adjacency — this failure class disappears structurally.
- **D-4 — Room size**: the intent may carry it (the model echoes stated
  dimensions); otherwise the archetype default; otherwise 12 × 4 × 9 m.
  Proportion semantics ("twice as long as wide") stay out of the grammar —
  the model cannot compute; it may only echo explicit numbers.
- **D-5 — Dress deferred.** Slice 1 names objects deterministically
  (`{type}_{n}` + prompt word) and sets `meshy_prompt` from the style
  words per type. LLM per-type naming is slice 2.
- **D-6 — The placement passes remain the enforcement layer** (design):
  solver output is validated by the same `apply_catalog` +
  `_placement_passes` code the v1 path runs. The solver is the *proposal*
  layer; nothing bypasses the review pipeline.

## Requirements

### R-1 — Intent model (`models/intent.py`)
`IntentOutput`: `archetype` (id or null), `room` (optional `{x, y, z}`),
`items` (1–24 of `{type, count 1–12, place: wall_north|wall_south|
wall_east|wall_west|floor|ceiling|null, note ≤80 chars or null}`),
`pairs` (0–8 of `{kind: near|faces|flank|avoid, a: type, b: type}`),
`style` (0–8 strings ≤40 chars). Types must be from the loaded rule
vocabulary (validated in code, not the grammar — the grammar stays
static per the Grammar Files directive).

### R-2 — Intent grammar (`engine/intent_grammar.py`)
Hand-written GBNF per the traps baked into `engine/grammar.py`; proven by
the same `_prove` checks; binding test compares rule names/keys against
`IntentOutput` mechanically.

### R-3 — Intent prompt builder (`engine/intent.py`)
System prompt carries **only** the type vocabulary, the place words, the
pair kinds, and the output contract (design: "the intent prompt carries
only the type vocabulary and relation words, not the rules"). Target
budget: ~400 tokens system + 400–800 reply (measured, not assumed).

### R-4 — Intent call
One grammar-bound call (`llm.complete`, same ChatML pattern), strip →
parse → `IntentOutput` validation; exactly one repair round on failure
(same D-2 contract as v1). Failures raise `IntentError` with attempts
attached — the caller falls back to the v1 path (logged, never silent).

### R-5 — Solver (`engine/solver.py`)
`solve_intent(intent, rules) -> SceneDescription`:
- room from intent/None-default (D-4); navmesh hint + player spawn at a
  clear floor position.
- wall fixtures: distributed along their wall with ≥ 1.0 m tangent
  spacing, doors centred-first; heights from the records (enforced later
  by apply_catalog anyway).
- floor furniture: grid placement in the free floor with the record's
  `near`/`spaced` minimums (tables ≥ 1.2 m apart where a relation or
  record states it; else 2.0 m default).
- `count_per`: chairs/stools spawned per table (by diameter table from
  the record relations), each with `parent_id` + `furniture_set` (D-3),
  ring-placed facing the table.
- fireplace/fixture clear zones: objects avoid the door apron and the
  fireplace front (the two clear relations seeded in Phase 1).
- every object: catalog defaults for scale/kind/mount; `apply_catalog`
  still runs afterwards (D-6).
- unsatisfiable requests become **warnings** on the result ("4 tables
  don't fit with 1.2 m spacing: placed 3"), never failures.

### R-6 — Pipeline wiring (`engine/scene_pipeline.py`)
`generate_scene(..., intent_mode=False)`: when true → intent call →
solver → dress-light → the SAME downstream contract (`SceneResult` with
`scene`, `generations`, plus `intent` and `solver_warnings` fields).
On intent failure: automatic fallback to the v1 path with a logged note
(R-4). The service exposes the mode via `WB_INTENT_MODE`.

### R-7 — Tests
- grammar: `_prove` traps + binding vs `IntentOutput`.
- solver (offline, no LLM): tavern intent → valid scene; chairs parented
  per count_per; tables ≥ min spacing; door centred on its wall; clear
  zones respected; over-count downgrades to warnings.
- pipeline: intent_mode=False produces byte-identical behaviour to today
  (v1 untouched); intent-error fallback path returns a v1 scene.

## Acceptance

- **A-1:** offline solver suite green; the tavern walkthrough intent from
  the design note produces a valid, overlap-free scene.
- **A-2:** live A/B on the tavern prompt — defects per scene (overlap,
  apron, sliver, floating), tokens, latency, recorded on #13 (WB-018).

## Amendment 1 — inventory completeness (OPEN design item, 2026-11-22)

**Observed live** (WB-031 browser testing; payload
`data/scenes_generated/tavern-20261122-220138.json`, intent seed
`1872164262`, reproduced deterministically off the same seed): the user
prompt explicitly asked for "round wooden tables and 2-3 wooden chairs at
each", but the intent model's inventory contained **only wall/ceiling
items** (2 doors, fireplace, 2 windows, 2 sconces, chandelier) — no
furniture at all. The solver never received it, so nothing was placed,
nothing was deferred to needs-placement, and the only warning was the
room-size expansion (whose "~20 m2 of furniture" text is misleading — that
footprint is the fireplace's clear zone, not furniture). The WB-034 B2
chair-ring mitigation did not fire because there were no tables either.

**Not a solver bug** — the solver faithfully placed what the inventory
had. The defect is intent-stage completeness: the model drops furniture
mentioned in the prompt.

**Candidate directions (decision needed before code):**
1. **Intent-prompt completeness instruction** — add an explicit rule to the
   intent prompt: transcribe EVERY furniture item the user mentions into
   inventory items; never omit furniture (cheapest; prompt-version bump).
2. **Completeness repair trigger** — after parsing, check the user prompt
   for furniture keywords absent from the inventory and run the existing
   repair round with that feedback (uses machinery that exists; fuzzy
   keyword matching is the risk).
3. **Solver-side cross-check warning** — surface "the prompt mentions
   tables/chairs but the inventory has none" to the user (visibility only;
   does not fix generation).

Also noted: the room-size warning's "furniture" wording overstates — it
counts clear-zone footprints (a fireplace alone reads as ~14 m2). Reword
when touching this area.



