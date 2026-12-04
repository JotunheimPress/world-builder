# WB-008 Spec — Prompt-to-Scene-JSON Pipeline

> **Status:** **approved 2026-11-10** (§11 decisions closed) — implementation
> may proceed. L-1's transport choice is verified on first live test.
> **Design source:** `docs/world-builder-architecture.md` §4.1 (umbrella) —
> this spec turns that design into numbered, testable requirements.
> **Task:** WB-008 in `docs/task_status_world-builder.md`
> **Coordination:** feeds #37 (WB-016 superset schema, blocked on #24);
> pattern guidance in #36; VRAM constraints in #34.

## 1. Scope

WB-008 delivers the core input half of the World Builder pipeline:

```
text prompt ──► prompt builder ──► context-budgeted KoboldCPP request
                (system prompt +   (GBNF grammar constrains output)
                 user prompt)          │
                                       ▼
                            strip-reasoning guard ──► JSON parse ──►
                            schema validation ──► SceneDescription (beta)
```

**In scope:** the beta scene-JSON schema, the prompt builder, the context
budget, the GBNF grammar, the LLM client interaction rules, and the
validation pipeline. **Out of scope:** Meshy calls (WB-011), the Godot
builder (WB-010), the frontend (WB-009), scene modification (WB-019), the
WB-016 superset schema and adapters (separate spec, blocked on #24).

## 2. Definitions

- **Budget** — the token budget applied to a KoboldCPP request: context
  window minus reserved reply space, minus continuation rounds.
- **Continuation rounds** — extra generation rounds allowed when the model's
  first answer would exceed the reserved reply space (Rhapsode uses 3).
- **Strip-reasoning guard** — removal of `<think>…</think>`-style reasoning
  blocks from model output before JSON parsing. Required because the shared
  backend may serve reasoning-capable models (GLM-4.5/4.6 Air with NoThink
  fallback).

## 3. Beta scene-JSON schema (`models/schema.py`)

World Builder owns this schema; **WB-016's superset will extend it** (#37),
so every field must be additive-friendly (no field the superset would need
to reinterpret).

- **S-1** — The schema is defined as Pydantic v2 models in
  `models/schema.py`, rooted at `SceneDescription`.
- **S-2** — `SceneDescription` fields (beta):
  - `schema_version: Literal["1"]` (required first field — the grammar
    emits it first so a reader can reject unknown versions early)
  - `name: str` (1–80 chars)
  - `description: str` (1–500 chars)
  - `rooms: list[Room]` — **exactly 1 item in beta** (validated; WB-016
    relaxes to many)
  - `player_spawn: PlayerSpawn`
- **S-3** — `Room` fields: `id: str` (slug), `name: str`, `size: Vec3`
  (meters; each axis 1.0–50.0), `objects: list[SceneObject]`,
  `lights: list[Light]`, `navmesh_hint: NavmeshHint`.
- **S-4** — `SceneObject` fields: `id: str` (slug, unique within room),
  `name: str`, `kind: Literal["primitive", "custom_model"]`,
  `primitive: PrimitiveKind | None`, `meshy_prompt: str | None`
  (required iff `kind == "custom_model"`; validated conditionally),
  `position: Vec3`, `rotation_deg: RotationDeg`, `scale: Vec3`,
  `collision: Literal["box", "cylinder", "sphere", "mesh", "none"]`.
  - **S-4.1** — `PrimitiveKind = Literal["CubeMesh", "CylinderMesh",
    "SphereMesh", "PlaneMesh", "PrismMesh", "TorusMesh"]` — the grammar
    must make impossible any primitive name outside this set.
- **S-5** — `Light` fields: `id: str`,
  `kind: Literal["omni", "spot", "directional"]`, `position: Vec3`,
  `energy: float` (0.1–16.0), `color: str` (`#rrggbb`).
- **S-6** — `PlayerSpawn` fields: `position: Vec3`, `facing_deg: float`
  (0.0–360.0).
- **S-7** — `NavmeshHint` fields: `floor_y: float`,
  `walkable_area: Literal["full_floor", "center_only"]`.
- **S-8** — `Vec3` fields: `x: float`, `y: float`, `z: float` (each
  −100.0–100.0, meters — for positions/sizes).
- **S-8.1** — `RotationDeg` fields: `x: float`, `y: float`, `z: float`
  (each −360.0–360.0, degrees). Added after live testing showed
  `rotation_deg` reusing `Vec3` wrongly capped legitimate rotations
  (e.g. a chair at 270° yaw) at the ±100 meter bound. Grammar unchanged
  (its `number` rule is unbounded; range enforcement stays in the schema).
  *(Amendment 2026-11-11 — applied to unblock e2e; flagged for user sign-off.)*
- **S-9** — Every model has `extra="forbid"` so unknown LLM-emitted fields
  fail validation rather than silently passing through.
  Rationale: 12 GB VRAM host — a small scene keeps one GBNF generation
  inside the reserved reply space (S-15).

## 4. Prompt builder (`engine/prompt_builder.py`)

- **P-1** — The builder emits a **system prompt** and a **user prompt**.
  The system prompt contains: the World Builder role statement, a compact
  description of every schema field with its allowed values and ranges, an
  explicit "emit fields in this exact order" instruction
  (mechanics-first: `schema_version`, `name`, `description`, `rooms`,
  `player_spawn` — matching Rhapsode's field-ordering lesson), and one
  worked micro-example (a 2-object room, small enough to fit the budget).
- **P-2** — The user prompt is the raw scene request from the caller
  (standalone UI text in beta; the WB-016 adapter supplies structured state
  later). The builder must not paraphrase or truncate it — oversize input is
  handled by the budget check (B-4), never by silent editing.
- **P-3** — The builder is a pure function: `(system, user) -> list[dict]`
  messages. No I/O, no client imports — independently unit-testable.
- **P-4** — Meshy awareness: when the request implies custom assets, the
  system prompt instructs the model to emit `kind: "custom_model"` with a
  concise `meshy_prompt` (object name + material + style, ≤ 120 chars), one
  object per asset. The grammar enforces the conditional requirement (S-4).

## 5. Context budget (`engine/budget.py`)

- **D-1 (decided 2026-11-10, approved)** — **Vendor a minimal local budget
  implementation rather than importing muninn.** Muninn is a sibling-repo
  dependency available only through container build contexts
  (`../muninn`), not importable from a jp-parent checkout or the
  world-builder container build. Beta copies the *semantics* of
  `muninn.context.reply_reserve(…, continue_rounds=N)` into
  `engine/budget.py` (~50 lines, unit-tested), with a comment pointing at
  muninn as the canonical implementation. Revisit at WB-016 when the
  container story is settled. Rationale: keeps WB-008 testable from the dev
  checkout today; avoids adding a cross-repo build dependency to the
  critical path.
- **D-1 Amendment 1 (decided 2026-12-03, approved by the owner)** — **Retire
  the vendored copies; `engine/budget.py` becomes a thin re-export of
  muninn.** The blockers D-1 was written around are gone: muninn is public,
  packaged (pyproject/setuptools), and installable from a jp-parent checkout
  via `muninn @ git+https://github.com/JotunheimPress/muninn@v0.1.0a2`
  (requirements.txt). Memory behaviour is prompt behaviour, so the pin is
  deliberate: the module keeps WB's call-site surface
  (`budget.reply_reserve`, `budget.max_prompt_tokens`,
  `budget.strip_reasoning`) but the logic lives in muninn, the canonical
  implementation. **Semantic change, intentional:** `reply_reserve` now uses
  muninn's real math `max_tokens + CONTINUE_TOKENS * rounds + SAFETY_TOKENS`
  (768 + 80·1 + 64 = **912** for the beta defaults) instead of the vendored
  linear `reserve_tokens * (1 + rounds)` (**1536**). More prompt room per
  generation at the same context window. The reserve constants live in
  muninn (`muninn.context.CONTINUE_TOKENS`, `SAFETY_TOKENS`); WB keeps only
  its own beta answer budget (768) and repair-round count (1, decision D-2)
  as module defaults. Covered by `tests/test_budget.py`, which binds the
  wrapper to muninn's implementation rather than to copied constants.
- **B-1** — `budget = context_window − reply_reserve`, where
  `context_window` comes from KoboldCPP (`/api/v1/config` or the launch
  config) and **must not be hardcoded**.
- **B-2** — `reply_reserve` = max scene-JSON size estimate + continuation
  headroom for up to **3 continuation rounds** (Rhapsode's value; scene
  JSON is bigger than prose beats, so the reserve is computed from the
  grammar's worst-case output size, not a fixed constant).
- **B-3** — Prompt tokens are estimated with the loaded model's tokenizer
  via KoboldCPP's tokenization endpoint when available; fall back to a
  chars/4 estimate, flagged in the log.
- **B-4** — If `(system + user + reserve) > context_window`: **fail with an
  explicit error** ("prompt too large for window: X > Y"). No silent
  truncation — a truncated scene instruction produces confidently wrong
  scenes. The caller (WB-009 frontend) owns presenting the error.
- **B-5 (beta note, 2026-11-11)** — Until the worst-case estimator exists,
  the beta reply cap is a **fixed 4096 tokens** (raised from the initial
  2048: tavern-class scenes measured ~2.5–3k tokens of JSON, so 2048 made
  the repair round structurally unable to succeed on both attempts). The
  B-2-derived estimator belongs with WB-016's schema evolution, since the
  caps it must be computed from may change there.

## 6. GBNF grammar (`engine/grammar.py`)

The existing file is narrative_engine's quest grammar — kept as reference,
replaced by a scene grammar. The KoboldCPP 1.111.2 parser traps encoded in
that file are binding requirements here:

- **G-1** — **One rule per line.** No rule may wrap; newlines separate rules.
- **G-2** — **No `/` inside character classes.** Alternation uses `"a" | "b"`
  between quoted strings only; character classes are `[a-zA-Z0-9_-]` style
  without slashes.
- **G-3** — **Bounded repetition only.** `{1,24}` forms, never unbounded
  `*`/`+` (the parser accepts them but generation can run away; the object
  cap S-10 is enforced as `{0,24}` at the grammar level).
- **G-4** — **Mechanics-first field ordering** in the root rule matches the
  system prompt's instruction (P-1) — grammar and prompt must agree or the
  model fights one of them.
- **G-5** — The root rule emits `schema_version` first, then the fixed field
  sequence of S-2. Free text (names, descriptions, meshy prompts) is
  constrained to a safe string class (no unescaped quotes/backslashes;
  JSON-string escaping rules spelled out in the grammar, per the quest
  grammar's escape handling).
- **G-6** — Enumerated fields (`kind`, `primitive`, `collision`, light
  `kind`) are pure alternations of their Literal values — the grammar makes
  invalid enum values *unrepresentable*, so schema validation of enums is a
  backstop, not the primary defense.
- **G-7** — Numbers: `Vec3` components and other floats use a grammar rule
  bounded by digit structure (at most 3 integer digits + optional
  fraction); exact range enforcement stays in the schema (S-8).
- **G-8** — The grammar is a module-level constant string with a
  self-check: `python -m engine.grammar` validates rule syntax (balanced
  brackets, one rule per line) and prints the rule count.

## 7. LLM client rules (`engine/llm.py`)

- **L-1** — Talk to KoboldCPP's **OpenAI-compatible** `/v1/chat/completions`
  with the grammar passed in KoboldCPP's supported field (the quest
  engine's native `/api/extra/generate` usage is the reference fallback if
  chat+grammar misbehaves — verify on first live test and record which
  transport shipped).
- **L-2** — Timeouts: connect 5 s, read 300 s (scene generation is a long
  single call). One automatic retry on transient connection errors; **no
  retry on grammar/HTTP 4xx** — those are bugs, not transients.
- **L-3** — Sampling: `temperature 0.7`, `top_p 0.95` as beta defaults;
  overridable per request. No reasoning-effort parameters (the
  strip-reasoning guard handles leakage).
- **L-4** — Every request logs: budget numbers (B-1/B-2), token estimate,
  grammar rule count, and wall-clock duration — the WB-018 harness reads
  these.

## 8. Validation pipeline (`engine/scene_pipeline.py`)

Order is binding; each stage's failure is distinct and reportable:

- **V-1** — `strip_reasoning` guard (local copy of muninn semantics, same
  D-1 rationale) removes `<think>…</think>` and leading reasoning fragments.
- **V-2** — `json.loads`; failure → "invalid JSON at position N".
- **V-3** — Pydantic validation of S-2..S-10; failure → field-level error
  list (`extra="forbid"` catches grammar leaks).
- **V-4** — On V-2/V-3 failure: **one repair round** — re-request with the
  validation error appended to the conversation ("your output failed
  validation: …; emit corrected JSON only"). Max 1 repair round in beta,
  separate from the 3 continuation rounds, to bound total cost.

## 9. Acceptance criteria

- **A-1** — Fixture set (shared with WB-018's harness, stored in
  `eval/scene_json/fixtures/`): empty room, furnished room (8–15 objects),
  Meshy-trigger room (custom models), pathological (very long prose,
  conflicting sizes, out-of-range values), and a 24-object cap case.
- **A-2** — Live run against the running KoboldCPP (`:5001`, pinned GGUF):
  **≥ 8 of 10** fixtures parse + validate on the first pass, **10 of 10**
  within the repair round, across 3 repeated runs (stability check).
- **A-3** — Every validation failure produces a caller-usable error
  (stage + detail), never a raw traceback.
- **A-4** — Budget check (B-4) demonstrably rejects an oversize prompt with
  the explicit error (unit test with a mocked small window).
- **A-5** — Unit tests (grammar self-check, schema round-trip, budget math,
  pipeline stages with a mocked client) pass without the backend running;
  live tests are marked and skippable.

## 10. Out of scope / follow-ons

WB-018 harness formalization, WB-016 superset + adapters (#37), WB-019
edit-patch grammar (#40), frontend integration (WB-009), Meshy execution
(WB-011 — the schema carries `meshy_prompt` but nothing calls Meshy yet).

## 11. Decisions (review closed 2026-11-10)

All three open questions approved with the spec's recommendations:

1. **D-1 approved** — vendored budget/strip helpers; muninn sibling-mount
   revisited at WB-016.
2. **Repair rounds = 1** in beta (V-4 stands as written).
3. **Schema shape = `rooms: list` of exactly 1** (S-2 stands); WB-016's
   multi-room support relaxes the bound additively without reshaping the
   grammar's root rule.

## Amendment (owner-requested 2026-12-04) — Scene naming discipline

*Owner feedback from the first full user run of WB-035: the LLM named a
tavern common room "Fantasy Tavern Common Room", which became the build
slug `fantasy-tavern-common-room-20261204-215153` under the project's
`godot/scenes/` — the setting adjective is redundant with the user's
project Title ("The Jolly Courtier") and pollutes every downstream
filename. Drafted as a WB-008 amendment because `name` is produced by the
prompt; mirrored to a `type:requirement` issue for review.*

The scene `name` is not free prose: it becomes the build-id slug
(`godot/scenes/<slug>-<stamp>/`) and the diagram/page name in the drawio
export. It should read like a **place label**, not a title.

- **R-N1 (prompt guidance)** — The system prompt's `name` field
  description (P-1) gains explicit guidance: `name` is a **short, generic
  location label** — 1–3 words naming the *kind of place* ("Common Room",
  "Wizard's Study", "Guard Post"). No setting or mood adjectives
  ("fantasy", "medieval", "cozy"), no leading article ("The …"), no
  proper nouns unless the user's prompt supplies one.
- **R-N2 (soft enforcement only)** — The validator (§8) MAY emit a
  `name_style` warning when `name` exceeds three words or starts with a
  known setting adjective; it must **never reject** the scene — naming is
  cosmetic and a hard fail would burn the repair round on style.
- **R-N3 (Title wins on presentation)** — User-facing labels prefer the
  **project Title** over `scene.name` (WB-035 History rows already do;
  the drawio diagram/page name should follow). `scene.name` remains the
  mechanical slug source — no renaming of existing artifacts.
- **R-N4 (no grammar/schema change)** — `name` stays a plain string;
  GBNF cannot enforce semantics and the schema is untouched.

Acceptance: across the next 10 live generations, ≥ 8 first-pass scenes
carry a 1–3-word generic location label (mirrors A-2's bar), and a unit
test pins the guidance text's presence in the built system prompt
(P-1 test).
