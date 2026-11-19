# WB-027 — Placement Memory, Phase 1: Rule Records as Data

**Status:** spec (approved 2026-11-19; implements
`docs/design-wb-027-placement-memory.md` Phase 1, issue #12 — decision
positions agreed between Manticore and Brian in the #12 thread)
**Scope:** extract placement rules from prompt prose and scattered code
constants into versioned rule records that the existing code reads.
**Behaviour is unchanged** — this phase moves the rules' *home*, not what
they do. Intent+solve generation (Phase 2), journal (3), learning (4),
archetypes (5): out of scope here.

## Decisions (from the #12 review, informed by the Muninn code review)

- **D-1 — Hybrid storage, refined by Muninn's reality.** The rule library
  is *not* a recall index (Muninn's store is text+vector+meta; rules are
  structured objects retrieved by exact type + alias first). Seed rules
  Bill can author live as **YAML in the repo** (`data/rules/`) — diffable,
  PR-reviewable artifacts. SQLite (`data/memory.db`) enters in Phase 3/4
  for learned rules and the scene journal.
- **D-2 — Schema-v1 one-shot generation stays the default path** until
  Phase 2 is measured; the intent+solve path lands behind a setting. No
  Phase-1 work; recorded so Phase 2 cannot silently remove the fallback.
- **D-3 — Rule records sit beside WB-016's superset schema**, not coupled
  to it; they fold in additively when WB-016 lands.
- **D-4 — Per-world first.** Phase 1 has only seed rules (global by
  nature); the per-world layering arrives with the DB in Phase 4.
- **N-1 — Muninn consumption:** installed from the jp-parent submodule in
  the container build with a tested-commit pin (npc_maker's `MUNINN_REF`
  pattern); the vendored `engine/budget.py` shim is then deleted. Not in
  Phase 1 (rules-as-data is pure code) — recorded for Phase 2/3.
- **N-2 — Embedding bake:** meaning-matching and semantic dedupe need
  `/app/models/embed` in our image (BGE int8 ONNX, CPU, zero VRAM).
  Alias/keyword retrieval works without it. Phase 4 concern.
- **N-3 — Proposal dedupe is structural, not embedding-based:** by
  `(type, relation, target)` key in code. `facts.DEDUPE_SIM` is tuned for
  prose stores of 8–40 items, not structured records. Phase 4.
- **N-4 — Learned rules are capped, curated rules protected:**
  `reinforce.evict(cap, curated=...)` so catalog/Bill rules can never be
  evicted by learned ones; evicted learned rules go to the recall index
  (consolidate's pattern). Phase 4.

## Requirements

### R-1 — Rule record schema and seed file
`data/rules/seed.yaml` holds one record per known object type plus a
`global` section. Record fields: `type`, `aliases` (list), `size`
(`{w,h,d}` single values in Phase 1 — the catalog's fixed defaults),
`mount` (`{anchor, relation, height}` or null), `collision`, `clearance`,
`apron`, `kind`, `primitive`, and `relations` (Phase-1 records may carry
the design note's relations as documentation; only the fields the existing
code consumes are enforced). `global` holds build constants the placement
passes read: `door_apron`, `wall_mount_floor_snap`, `embedded_thickness_max`,
`hanging_min_bottom`, `association_default_caps`, `wall_thickness`.
Every record carries `provenance: {source: catalog|prompt_notes|builder,
version: 1}`. The file is hand-maintained and reviewed in PRs (D-1).

### R-2 — `engine/rules.py` loader
Loads `data/rules/*.yaml` into typed, validated records (Pydantic models;
PyYAML is already available). Layered load with explicit precedence
**seed → bill → learned** (Phase 1: only the seed layer has content; the
signature reserves the later layers so Phase 4 adds `data/memory.db`
without a call-site change). Missing or invalid file → code defaults
(see R-6) plus a logged warning; a loader failure never blocks generation.

### R-3 — Catalog built from records
`engine/catalog.py`'s `CATALOG` dict is constructed from the R-1 records
instead of inline `CatalogEntry(...)` literals. The `CatalogEntry` dataclass
and its consumers (`apply_catalog`, `catalog_api`) are unchanged — only the
data's home moves. The 17 tavern types map 1:1; a record's `size.w/h/d`
fills `default_scale` (w, h, d), `mount` fills `default_mount`.

### R-4 — Build/placement constants read from records with code fallback
`godot_builder/build.py` reads `door_apron`, `wall_mount_floor_snap`,
`embedded_thickness_max`, `hanging_min_bottom` and `association_default_caps`
from the rules' `global` section via the loader, falling back to the
current hardcoded values when the section is missing. The constants'
existing module-level names stay (call sites unchanged); their
*definitions* become the fallback defaults.

### R-5 — Prompt prose shrinks to the vocabulary
`engine/prompt_builder.py` `_FIELD_NOTES` drops the placement-behaviour
lines the rules now own (type heights, chair/table spacing, "the builder
also enforces…"), keeping the schema-format lines (output shape, mount
syntax, association syntax). The type vocabulary is generated from the
loaded records so a new record extends the vocabulary without a prompt
edit. Net effect: the notes block shrinks by the measured prose tax
(design note: ~1,400 tokens/request) while every enforced rule is still
enforced — by the code that already enforces it.

### R-6 — Retrieval miss path (the #12 ask)
A type absent from every rules layer falls back to built-in code defaults
and logs a warning naming the type. No scene fails because a rule record
is missing; nothing is silently absent.

### R-7 — Tests
- Golden test: for the 17-type tavern fixture, `apply_catalog` output and
  `_placement_passes` derived transforms are **byte-identical** to the
  pre-refactor values (committed as fixture constants).
- Loader tests: valid seed loads; missing file → defaults + warning;
  malformed record → skipped with warning, remaining records load;
  precedence seed→bill→learned overrides the right fields.
- Prompt test: `_FIELD_NOTES` no longer contains the moved placement lines;
  the type vocabulary matches the loaded records.
- All existing suites stay green.

## Acceptance

- **A-1:** golden placement test passes unchanged — same fixtures, same
  derived transforms as the pre-Phase-1 code.
- **A-2:** measured prompt-token delta recorded in the task notes
  (before/after character count of the notes block on the tavern prompt;
  the design note's ~1,400-token figure is the baseline).
- **A-3:** all suites green; no behaviour change visible in the UI or the
  built `.tscn` for the tavern prompt.


---

# Phase 2 — The Solver (draft)

**Status:** draft for review on #12. Two sections: **the solver** (S-1 to
S-10, stage 3) and **the intent call** (I-1 to I-8, stage 1). The **intent
model** in S-1 is the contract between them.
**Scope:** stage 3 of the design note's pipeline. Given an intent and the
rule records, produce a schema-v1 `SceneDescription` with every coordinate
filled in. The solver **proposes**; the existing placement passes
(`_placement_passes`: mount math → R-A2 → R-A1 → caps → overlaps → R-A4)
stay the **enforcement** layer, unchanged (agreed on #12).

## Principles

- **The solver writes schema v1, nothing new.** Its output goes through
  `apply_catalog`, the review pipeline (WB-025/026) and the builder exactly
  as an LLM-written scene does. No downstream code learns that a solver
  exists. Rule fields never appear in scene JSON (D-3).
- **The solver aims to make enforcement a no-op.** On a well-formed intent,
  the enforcement passes should move nothing. Every correction they make
  to a solver proposal is a **solver defect**: recorded (S-8), never hidden.
- **Deterministic.** Same intent + same rules → byte-identical scene. No
  randomness and no seeds. Ties are broken by a fixed order (S-4) so golden
  tests work the way Phase 1's do.
- **Pure.** Plain data in, plain data out, no I/O and no LLM calls.
  `engine/solver/` is a package of small modules (WB-024 standard), and it
  reuses `godot_builder/placement.py`'s geometry (`xz_overlap`,
  `inside_shell`, `wall_tangent_place`, `rotated_half_extents`) instead of
  copying it.
- **Behind a setting (D-2).** `generation.mode = v1 | intent` (env
  `WB_GENERATION_MODE`), default `v1` until the S-10 measures are in.

## S-1 — Input: the intent model

`engine/solver/intent.py`, Pydantic. The stage-1 grammar emits exactly this
shape; the solver also accepts it from tests and fixtures directly.

```yaml
name: Tavern Common Room                 # passes through to scene.name
description: A low-beamed medieval tavern with a stone hearth.   # → scene.description
archetype: tavern_common_room | null     # Phase 5 fills archetypes; Phase 2 reads only a hand-seeded few
room: {w: 9.0, d: 7.0, h: 2.6}           # any field may be null → S-3 sizing
ceiling: low | normal | high | null
items:                                   # 1–16 entries; counts expand them
  - {type: fireplace, count: 1, wall: far,  style: [stone, big]}
  - {type: bar,       count: 1, wall: side}
  - {type: stool,     count: 5, along: bar}
  - {type: round_table, count: 4, zone: floor}
  - {type: chair,     per: round_table}             # count from count_per
  - {type: door,      count: 1, wall: entry}
  - {type: window,    count: 2, wall: entry, flank: door}
  - {type: barrel,    count: 4, behind: bar}
  - {type: sconce,    count: 4, wall: any}
style: [medieval, dark oak, stone]
```

- `type` is from the rule vocabulary, or a word the S-2 retrieval resolves.
- Each item has exactly one placement hint: `wall` (role: `entry | far |
  side | any`), `zone` (`floor | center | corner | any`), `along`,
  `behind`, `near`, or `per` (target type). `zone: any` means "no
  preference". Hand-written fixtures may omit the hint, which means the
  same thing. `count` (1–24, default 1), `flank` and a per-item `style`
  may sit beside it.
- No coordinates, ids, object names or lights. The solver derives all of
  those. `name` and `description` are the scene's, because the solver can't
  invent them.
- Wall roles carry no street/compass hint in Phase 2. S-3's fixed mapping
  applies (Q-2).

## S-2 — Rules in, and the retrieval miss path

For each item type: exact record → alias → (Phase 4, with N-2) meaning
match. A type that matches nothing gets the R-6 path: generic floor item,
catalog-default size or the intent's size, a warning in the solve report
naming the **original word** (the miss list feeds new aliases).

**Seed gaps Phase 2 must close.** The tavern walkthrough needs records that
don't exist yet, because Phase 1 transcribed the catalog 1:1:

| Gap | Today | Phase 2 |
|---|---|---|
| `bar` | alias of `table` | own record: `against` a wall, `behind` gap 0.9 m, `count_per` stool along front |
| `stool` | alias of `chair` | own record: `spaced` 0.6 m along a parent's front, 0.35 m off its face |
| `count_per` | on `round_table` targeting itself | moves to the **spawned** type (`chair.count_per: {target: round_table, …}`), as the design note has it |
| light emission | the LLM writes lights | `emits: {kind, energy, color, offset}` on `sconce`, `torch`, `chandelier`, `fireplace` |

A seed change from Phase 1 data is a reviewed PR, and the Phase 1 golden
test must stay green after it. The new records change only the solver path.

## S-3 — The room frame

1. **Size.** Intent `room` fields win. Missing fields come from the archetype
   default. With neither, the footprint is the sum of the inventory's
   footprints, including keep-out zones and chair rings, × 2.5 (circulation
   factor, a tunable in the rules' `global`), at 4:3 aspect, rounded to 0.5 m and
   clamped to 4–20 m. Height: `low` 2.6, `normal` 3.2, `high` 4.5 m (rules
   `global`).
2. **Wall roles → compass walls.** Fixed mapping, so it's deterministic and easy
   to explain in review: `entry` = `wall_south` (the player starts there,
   facing north); `far` = `wall_north`; `side` = `wall_east`, then
   `wall_west`; `any` = whichever wall S-4 finds free, in the order east,
   west, north, south.
3. **Zones.** The floor rectangle minus wall bands. Each placed item adds
   keep-out zones from its rules (`clear_zone`, door `apron`, `behind`
   service gaps), and later items treat those as blocked.

## S-4 — Placement order

The solver places items in this order. Later stages see everything earlier
stages placed as blockers. Within a stage, items are ordered by intent order,
then type name.

| # | Stage | Types (by rule, not by name) | Method |
|---|---|---|---|
| 1 | Openings | wall `embedded` (door, window) | Door centred on its wall. Then `flank` pairs around their target, then `spaced` slots. Uses `wall_tangent_place` |
| 2 | Wall-backed anchors | floor items with `against` / wall hint (fireplace, bar, shelf) | Centred on the role wall (± its offset hint). Adds `clear_zone` / `behind` keep-outs |
| 3 | Behind | `behind: X` (barrels) | Pack inside X's service gap, row along the wall |
| 4 | Floor anchors | `zone: floor` parents (tables) | Grid in free floor (S-5) |
| 5 | Children | `count_per` / `near` / `along` (chairs, stools) | Rings or rows around the parent (S-6) |
| 6 | Wall decor | wall `adjacent` (sconce, painting, mirror, torch) | Slots between openings and anchors, then `spaced` |
| 7 | Ceiling | `hanging` (chandelier) | `within_zone` centroid: over the tables' centroid. Skipped when `ceiling: low` and height < bottom + `hanging_min_bottom` |
| 8 | Floor decor | collision `none` floor items (rug, plant) | Under or beside their zone, then corners |
| 9 | Spawn & lights | — | Spawn inside the door apron, 0.5 m in, facing in. Lights from `emits`, parented to their fixture |

Wall items are emitted as `mount` + `offset_along`, never as raw positions,
so the builder's mount math stays the only place wall coordinates are made.
Children get `parent_id` + `association: furniture_set`, so R-A1 and the
caps pass understand them exactly as they do today.

## S-5 — Floor anchors (the grid)

- Candidate centres on a 0.25 m lattice over the free region. Legal if the
  footprint, plus its `clearance` and its children's ring, sits inside the
  shell with the rule's wall gap (`round_table` ≥ 1.0 m). It must also miss
  every keep-out and stay ≥ the rule spacing from other anchors (1.2 m).
- Pick by **farthest-point**: the first anchor goes nearest the free region's
  centroid. Each next one maximises the minimum distance to those already
  placed. Ties break by smaller z, then smaller x. This spreads tables
  evenly without a search.
- When fewer fit than asked, place as many as fit and report it (S-7).

## S-6 — Children

- `count_per` resolves the count from the parent's size (`by_diameter`:
  nearest key ≤ diameter; `per_metre_of_long_side`). An explicit intent
  `count` overrides it.
- **Rings** (round parents): even angular spacing, starting at the angle
  facing the room centroid. Radius = parent radius + `edge_gap` midpoint +
  child half-depth. Children face the parent (`faces: target`).
- **Rows** (`along` / rectangular parents): even spacing along the named
  face, at the rule's offset.
- A child slot that hits a blocker is dropped; the solver doesn't shift it.
  Shifting is the enforcement layer's job, and a dropped slot is honest where
  a shifted one is a hidden defect. Drops are reported.

## S-7 — Unsatisfiable intents and the object cap

`Room.objects` is capped at **24** (`MAX_OBJECTS`, grammar G-3). The
walkthrough's tavern expands to 38 objects: 4 tables × 4 chairs alone are
20. The solver isn't bound by the grammar, but the schema still applies.
**Open decision Q-1** below. Until it's settled the solver
trims to the cap by this fixed priority, lowest dropped first:

1. openings (door, windows) — never dropped
2. wall-backed anchors (fireplace, bar)
3. floor anchors (tables)
4. children (chairs, stools) — dropped evenly across parents, not
   parent-by-parent
5. behind items (barrels)
6. wall decor, ceiling, floor decor

Every trim, drop or fit failure becomes a line in the **solve report**:
`{level: warn|info, item, asked, placed, reason}`. For example: *"round_table:
asked 4, placed 3: 1.2 m spacing in 9.0 × 7.0 m"*. The UI shows it where
`catalog_notes` show today.

## S-8 — Solver defects (the proposal/enforcement contract)

After solving, the pipeline runs `_placement_passes` on the solver's scene
(as the builder will) and diffs it against the proposal:

- Any object whose derived origin moved > 0.01 m, or whose yaw changed,
  is a **solver defect**: `{object_id, type, pass, delta_m}`. `pass` is the
  first enforcement pass that moved it (R-A2, R-A1, caps, overlaps). That
  needs `_placement_passes` to record which pass moved what. The caps and
  overlap passes already append per-object warnings, but R-A2 and R-A1 only
  call `logger.warning`. They must also append a tagged warning to the
  object's list. That changes reporting, not placement: the Phase 1 golden
  derived transforms must stay byte-identical. The golden's warning strings
  get regenerated in the same PR, and the reviewer checks that diff.
- A spawn relocation by R-A4 is a defect too.
- Phase 2 stores defects with the run (in `_LAST` and the generation
  metadata). Phase 3's journal persists them.
- The target is **zero defects** on every S-10 fixture. A defect found live
  becomes a new fixture.

## S-9 — Pipeline wiring

`generate_scene` in `intent` mode: intent call (stage 1, its own grammar,
one repair round as today) → S-2 rules → solve → S-8 diff → `SceneResult`
with `scene`, `solve_report`, `defects`. `service.generate` is unchanged
past that point (`apply_catalog`, `_LAST`, review). In `v1` mode nothing
changes. If the intent call fails both attempts, the run fails the same
way v1 does; it does **not** silently fall back to v1. The setting chooses
the path, so a measurement is never a silent mix of both.

Names and `meshy_prompt` (the design note's stage 4 "Dress") are not part of
this section. Phase 2 names objects `<Type> <n>` with `kind: primitive`.
Dress is a follow-on once the solver measures well.

## S-10 — Tests and measures

- **Solver fixtures** (`tests/fixtures/intents/*.yaml` → golden scenes):
  the walkthrough tavern; a minimal room (door + 1 table); an over-full
  room that must trim (S-7); a low-ceiling room (no chandelier); an
  unknown type (miss path); `flank` and `behind` cases. Each asserts:
  schema-valid, byte-identical to golden, **zero S-8 defects**, and
  WB-021 `scene_check` clean (no overlap, nothing floating, no sliver gaps,
  door apron clear).
- **Determinism:** each fixture solved twice → identical bytes.
- **Live comparison** (v1 vs intent, same prompt set, same model):
  defects per scene (WB-021 + S-8), prompt and reply tokens, latency,
  review edits per scene. WB-018 isn't built yet. Until it is, a scripted
  run over the fixture prompts records these in the task notes. **The
  default flips to `intent` only on these numbers** (D-2).

---

# Phase 2 — The Intent Call (draft)

**Scope:** stage 1 of the design note's pipeline. One grammar-bound LLM call
turns the user's prompt into the S-1 intent: *what is in the room and
roughly where*. It writes no coordinates. The model does what a 9B model is good
at (reading a description, naming things, counting) and none of what
WB-022 showed it's bad at (geometry).

## I-1 — Shape of the call

Same transport and contract as v1 generation (`llm.complete`, native
endpoint, ChatML via `_to_chatml`, prefilled empty think block):

1. `build_intent_prompt(user_prompt)` → system + user messages (I-4).
2. One call bound by the intent grammar (I-2), `max_length =
   MAX_INTENT_TOKENS = 1024`. The full tavern intent is ~400–600 tokens,
   so 1024 leaves room without repeating v1's 2048 → 4096 lesson.
3. `strip_reasoning` → `json.loads` → `Intent.model_validate` (I-3).
4. On a parse or schema failure, **exactly one repair round**, the same as
   v1 (WB-008 D-2): the model sees its rejected output and the error, under
   the same grammar. A truncated reply goes straight to repair without being parsed.
5. If the second attempt also fails, `SceneGenError`, with both attempts attached. No silent fallback
   to v1 (S-9).

The generation metadata records `stage="intent"` / `"intent-repair"` and
the intent prompt version, so v1 and intent runs never mix in the logs.

## I-2 — The grammar

`engine/intent_grammar.py`, **hand-written and reviewed by eye**, under the
same KoboldCPP 1.111.2 rules as `engine/grammar.py`: no underscores in rule
names, every JSON structural character quoted, enums as their own rules,
`|` only at rule level, bounded repetition. It reuses `grammar._prove`
(made public as `prove_grammar`) rather than copying it.

```
q ::= ["]
root ::= "{" q "name" q ":" string "," q "description" q ":" string "," q "archetype" q ":" idOrNull "," q "room" q ":" roomHint "," q "ceiling" q ":" ceilingKind "," q "style" q ":" styleList "," q "items" q ":" "[" item ("," item){0,15} "]" "}"
roomHint ::= "{" q "w" q ":" numOrNull "," q "d" q ":" numOrNull "," q "h" q ":" numOrNull "}"
item ::= "{" q "type" q ":" id "," place ( "," q "count" q ":" count )? ( "," q "flank" q ":" id )? ( "," q "style" q ":" styleList )? "}"
place ::= q "wall" q ":" wallRole | q "zone" q ":" zoneKind | q "along" q ":" id | q "behind" q ":" id | q "near" q ":" id | q "per" q ":" id
wallRole ::= q "entry" q | q "far" q | q "side" q | q "any" q
zoneKind ::= q "floor" q | q "center" q | q "corner" q | q "any" q
ceilingKind ::= q "low" q | q "normal" q | q "high" q | null
count ::= "2" [0-4] | "1" [0-9] | [1-9]
styleList ::= "[" (styleWord ("," styleWord){0,5})? "]"
styleWord ::= q [a-z0-9 ]{1,32} q
idOrNull ::= id | null
numOrNull ::= number | null
id ::= q [a-z0-9_]{1,32} q
number ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)?
string ::= q ( [^"\\] | "\\" ( ["\\bfnrt] | "u" [0-9a-fA-F]{4} ) )* q
null ::= "null"
```

Design choices worth reviewing:

- **`type` is a free `id`, not an enum.** An enum would have to be
  generated from the rule records, and the grammar directive forbids runtime
  generation. It would also hide the misses: a model forced into an enum picks the nearest
  wrong type silently. A free id lets "settle" or "trestle" through to
  S-2, where an alias match or the R-6 miss path handles it *and logs the
  word*. The vocabulary reaches the model through the prompt (I-4) instead.
  `archetype`, `along`, `behind`, `near`, `per` and `flank` are ids for the
  same reason.
- **Fixed key order.** `name → description → archetype → room → ceiling →
  style → items`, and `type` first in each item. The model commits to the
  room before listing its contents, as v1 commits to `rooms` before
  `player_spawn`.
- **The placement hint is required** (`place` has no `?`), so every item
  says where it goes. When the prompt gives no location, the model writes
  `"zone": "any"`. A required slot is easier for a small model than an
  optional one it has to decide to emit.
- **No coordinates by construction.** The only numbers the grammar admits
  are the room dimensions and counts.
- **Style words are lowercase letters, digits and spaces**, ≤ 32 chars, ≤ 6
  per list. No hyphens, so the class stays clear of KoboldCPP's character-class
  parsing. "dark-oak" is written "dark oak".

## I-3 — Validation after the grammar

`Intent` (S-1, `engine/solver/intent.py`) checks what the grammar can't. Then
it sorts problems into **repairable** (trigger the I-1 repair round) and
**tolerable** (a solve-report line, then carry on):

| Problem | Class | Handling |
|---|---|---|
| room dimension outside 1.0–50.0 (v1's `room.size` range) | repairable | schema error |
| `name` > 80 chars or `description` > 500 | repairable | schema error |
| `count` on a `per` item | tolerable | count wins (S-6), info line |
| `along`/`behind`/`near`/`per`/`flank` names a type not in `items` | tolerable | hint becomes `zone: any`, warn |
| `type` not in the vocabulary | tolerable | S-2 alias → R-6 miss path, warn with the word |
| `archetype` unknown | tolerable | treated as null, info |
| two items with the same type and hint | tolerable | merged, counts summed, info |
| expanded count > the object cap | tolerable | S-7 trims |

The rule of thumb: repair only what the solver *can't* work with. A 9B
model rarely fixes a wrong cross-reference on a retry, and a repair round
costs a full call, while the solver handles these cheaply and visibly.

## I-4 — The prompt

`engine/intent_prompt.py`, version `wb027-intent-1`. The system prompt is
built from the rule records and the `Intent` model, so it can't drift from
either (the v1 P-2 principle):

- **Task line:** "List what is in this room and roughly where. Reply with
  ONE JSON object. Never write coordinates."
- **Vocabulary line:** `type_vocabulary()`, generated from the records, so
  a new record extends it without a prompt edit (R-5). It includes `bar`
  and `stool` once S-2 adds them.
- **Hint words, one line each:** the wall roles (`entry` = where people come
  in, `far` = opposite the entry, `side`, `any`), zones, and the five
  relations (`along`, `behind`, `near`, `per`, `flank`). Each gets a
  six-to-ten-word gloss.
- **Five semantic rules**, the only behaviour prose:
  1. one item entry per type per placement; use `count`, never repeat an
     entry;
  2. seating around tables is `{"type": "chair", "per": "<table type>"}`
     with no count unless the prompt gives one;
  3. a fixture's fire, logs, glass and lights are **not** items, because the
     builder makes them;
  4. use the prompt's own style words, lowercase, in `style`;
  5. when the prompt gives no location, `"zone": "any"`.
- **No rule records and no numbers** (spacing, heights, gaps): those
  live in the solver. The design note's case for injecting a semantic rule
  ("flank") is covered by the hint glosses. Per-type rule injection under a
  cap stays a Phase 4 option if live misses show the need.
- **No few-shot example**, matching v1's P-4, pending Q-4.

**Budget target:** system prompt ≤ 500 tokens (the design note estimates
~400), against v1's 1,168 after Phase 1. Measured, not assumed: the token
count goes in the task notes with the S-10 measures.

## I-5 — What the intent run keeps

`SceneResult` in intent mode also carries the validated `intent` and its
I-3 notes. `_LAST` stores the intent beside the scene, so the review UI can
show *what the model asked for* next to *what the solver placed*. Phase 3's
journal persists the intent with the run. It's the "Intent" row of the
design note's working state.

## I-6 — Files

| File | What |
|---|---|
| `engine/intent_grammar.py` | static GBNF text (I-2) + `get_intent_grammar()` |
| `engine/intent_prompt.py` | `build_intent_prompt`, `build_intent_repair_prompt` |
| `engine/solver/intent.py` | `Intent` model + I-3 checks (shared with S-1) |
| `engine/scene_pipeline.py` | `generate_scene` branches on `WB_GENERATION_MODE` (S-9) |
| `engine/grammar.py` | `_prove` → public `prove_grammar` (no behaviour change) |

## I-7 — Tests

- **Grammar proof:** `prove_grammar(INTENT_GBNF)` passes; the KoboldCPP trap
  checks run on the new text as on the old.
- **Binding** (`tests/test_intent_grammar_binding.py`, mirroring
  `test_grammar_binding.py`): the grammar's keys, enum values (`wallRole`,
  `zoneKind`, `ceilingKind`) and caps (`{0,15}` items, `{0,5}` style words,
  count ≤ 24) match the `Intent` model, compared mechanically.
- **Prompt:** the vocabulary line equals `type_vocabulary()`. The prompt
  contains no digits except the cap numbers and the version, which catches
  placement numbers creeping back in. System-prompt token count ≤ 500.
- **Validation:** one case per I-3 row, asserting repairable vs tolerable
  and the report line.
- **Pipeline (mocked LLM):** intent → solve → scene, repair-round path,
  truncation path, both-fail → `SceneGenError`, `v1` mode untouched.
- **Live (KoboldCPP, fixed seed):** the walkthrough tavern prompt plus the
  S-10 fixture prompts. Scored on **type recall** (every type the prompt
  names appears in the intent), **hint accuracy** (fireplace on `far`, door
  on `entry`, stools `along` bar, chairs `per` table) and **repair rate**.
  These go in the task notes beside the S-10 numbers.

## I-8 — Acceptance (both sections together)

Phase 2 is done when, on the fixture prompts:

- the intent path is schema-valid with **zero S-8 solver defects**;
- WB-021 `scene_check` is clean on every built scene;
- prompt + reply tokens are **at most half** of v1's on the same prompts;
- type recall ≥ 95%, and repair rate ≤ v1's;
- v1 mode is byte-identical to before (Phase 1 golden, v1 suites green).

Flipping the default to `intent` is a separate, later decision, made on
these numbers plus review edits per scene from live use (D-2).

## Open decisions (Phase 2)

- **Q-1 — Object cap.** (a) Raise `MAX_OBJECTS` for solver output only (the
  cap exists for the grammar; the builder handles more). (b) Raise it for
  everyone (v1's grammar keeps its own `{0,23}`). (c) Keep 24 and trim
  (S-7). Proposed: **(a), to 64**, pending a check that the plan view and
  builder stay fast at 64.
- **Q-2 — Wall role mapping.** S-3 fixes `entry = south`. If WB-016 or the
  world profile (Phase 3) will carry a real street-facing direction, the
  mapping should read it then. Proposed: fixed now, profile-driven in
  Phase 3.
- **Q-3 — Archetypes in Phase 2.** S-3 reads a hand-seeded archetype for
  room size and zones. Seed just `tavern_common_room` now
  (`data/rules/archetypes.yaml`), or defer all archetypes to Phase 5 and
  size from inventory only? Proposed: seed the one.
- **Q-4 — One few-shot example in the intent prompt.** v1 has none (P-4)
  because its grammar carried the whole shape. The intent task is
  semantic (choosing hints, `per` vs `count`), and one short example may
  buy more hint accuracy than it costs (~150 tokens). Proposed: ship
  without one, and add it only if I-7's live hint accuracy is under 90%.
