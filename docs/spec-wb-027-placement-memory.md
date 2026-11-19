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

# Phase 1.1 — Enforced Per-Type Invariants (added 2026-11-19)

**Trigger:** the first live run on the v11 prompt (`wb027-rules-11`,
2026-11-19 19:22) regressed exactly where the removed prose had been the
*only* enforcement: the model emitted a door `mount.height = 1.2` (v10's
prose said "height EXACTLY 0" and got 0.0), sconce heights 1.6 (rule
1.8–2.2), and degenerate fixture scales (sconce pancakes 1.2 × 0.2,
chandelier disc 1.5 × **0.1**). Lesson recorded: **a rule may only leave
the prompt when code enforces it** — fill-when-absent was not enough.

## Requirements

### R-8 — Per-type invariants enforced by the catalog pass, driven by records
Three new optional record fields (spec R-1 extension), enforced in
`apply_catalog` **even when the model emitted a value** — the same
invariant-over-emitted-values class as the amendment-4 thickness clamp.
Every correction emits a `rules:` note for the review pane.

- `floor_reaching: true` (door): a wall-mounted object of this type gets
  `mount.height = 0.0` **always** — floor-reaching openings sit on the
  floor whatever the model said.
- `mount_height_range: [lo, hi]` (window, painting, mirror, sconce,
  torch): wall-mount `height` clamped into the range.
- `scale_ranges: {w: [lo, hi], h: [lo, hi], d: [lo, hi]}` (wall/ceiling
  fixtures only in Phase 1.1: door, window, painting, mirror, sconce,
  torch, chandelier): emitted scale clamped per axis. Wall mounts clamp
  post-canonical-reorder axes (w=x, h=y, d=z); floor/ceiling mounts clamp
  every axis to the union bounds (symmetric fixtures). Floor furniture
  and multi-part assemblies (fireplace) are deliberately **out of scope**
  — one range cannot fit a fireplace's hearth vs. its logs; the Phase-2
  solver owns assemblies.

Rationale for clamping emitted values: the plan editor never edits scale
or mount height, so this cannot fight a user drag; precedence remains
user > catalog for everything the editor touches.

### R-9 — Tests
- door with emitted `mount.height = 1.2` → forced to 0.0 with a note (the
  live regression, as a test).
- sconce height 1.6 → 1.8; door scale (2.5, 1.0, 0.1) → (2.5, 1.8, 0.1);
  sconce (1.2, 0.2, 0.2) → (0.6, 0.2, 0.2) — each with `rules:` notes.
- in-range values produce **no** notes (the golden tavern scene stays
  byte-identical — A-1 still holds).

## Acceptance (Phase 1.1)

- **A-4:** golden placement tests pass **unchanged** (all fixture values
  in the golden scene are in range).
- **A-5:** live run — the generated door rests on the wall floor and
  wall fixtures sit at rule heights without manual edits.

