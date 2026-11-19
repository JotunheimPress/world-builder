# WB-027 — Placement Memory: per-item rules, and short / medium / long-term memory

**Status:** design note (approved 2026-11-19, issue #12); Phase 1 spec'd in
`docs/spec-wb-027-placement-memory.md` (issue #13). Decision positions
D-1..D-4 recorded in the #12 thread.
**Origin:** 2026-11-19 discussion. Placement rules are being written by hand as prompt
prose, and the prompt is running out of room for them.
**Coordinates with:** WB-016 (Brian's superset schema — rules and intents must fold in
additively), WB-018 (eval harness — the measure for every phase), WB-019 (edit
instructions), WB-024 (token-budget hygiene), WB-025/026 (the review pipeline that
produces the edits this design learns from).

## The problem, measured

Placement rules live in three places that don't know about each other:

| Where | What | Cost |
|---|---|---|
| `engine/prompt_builder.py` `_FIELD_NOTES` | 39 lines of prose: heights, chair/table spacing, opposite walls, fixture lights, chandelier drops, door thickness… | **~1,400 tokens on every request**, whether the scene has a chandelier or not. v3 → v10 in two days: each live defect added prose |
| `engine/catalog.py` | per-type size, mount, clearance (17 tavern types) | free (code) |
| `godot_builder/build.py` / `placement.py` | slot spacing, association caps, overlap push, spawn clearance | free (code), but the constants are scattered |

And the model still writes every coordinate: the reply is a full scene JSON (budget 4,096
tokens) in which a 9B model does geometry — the failure class WB-022 already named
("anything the model must compute geometrically is a failure source"). Several prompt
lines say "the builder also enforces this": the prompt is paying tokens to teach rules
the code already applies.

Every new item type or rule makes the prompt longer, so the approach runs out of
context exactly as the vocabulary grows past the tavern.

## The idea in one paragraph

Rules become **data, per item type**, applied by **code**. The model is asked only what
it is good at — *what is in the room and roughly where* (an inventory with semantic
relations, a few hundred tokens) — and a solver places everything using the rules for
just those items. Memory then works at three time scales: **short-term** is this
generation's working state, **medium-term** is this world/building and this session's
decisions, **long-term** is the rule library and room archetypes, which grow from Bill's
own corrections.

## Long-term memory: the rule library (per item)

One record per item type, versioned, in `data/memory.db` (SQLite; single-user tool per
WB-005, no server). The existing catalog entries are its seed.

```yaml
type: chair
aliases: [stool, seat]                      # also matched by meaning (see Retrieval)
size: {w: [0.4, 0.55], h: [0.8, 1.0], d: [0.4, 0.55]}
mount: {anchor: floor, relation: on}
relations:
  - near:  {target: [table, round_table], edge_gap: [0.3, 0.5], faces: target}
  - count_per: {target: round_table, by_diameter: {1.2: 3, 1.8: 4, 2.4: 6}}
  - count_per: {target: table, per_metre_of_long_side: 1, both_sides: true}
  - avoid: {target: [door], zone: apron}
provenance: {source: catalog | bill | learned, version: 3, confidence: 0.9, seen: [dates]}
```

More examples, tavern-shaped:

| Item | Rules (abridged) |
|---|---|
| window | wall `embedded`, sill 0.9–1.2 m, ≥ 0.5 m from other wall fixtures, not within a door apron, `flank` relation allowed ("windows flanking the fireplace") |
| fireplace | wall-backed, centred ± 1 m on its wall unless told otherwise; **clear zone** 1.2 m in front (no tables/chairs; a rug may enter); its fire/logs/hearth are code-built parts; its light shares its mount |
| door | wall `embedded`, height 0, apron 1.2 m clear inside; never on the fireplace's wall unless asked |
| round_table | ≥ 1.0 m from walls, ≥ 1.2 m between tables (chair clearance), keep out of fireplace clear zone and door aprons; spawns its chairs (`count_per` above) |
| bar | against a wall, 0.9 m service gap behind it, stools along the front at 0.6 m spacing, 0.35 m from the bar face; barrels/shelves belong to the service gap |
| sconce / torch | between windows on a wall, 1.8–2.2 m, ≥ 1.5 m apart |
| chandelier | ceiling, over the room's busiest zone (tables), bottom ≥ 2.2 m |

The relation vocabulary is small and closed, so the solver can implement each one once:
`near`, `faces`, `against`, `flank`, `spaced`, `count_per`, `avoid`, `clear_zone`,
`within_zone`, `behind`. A new item type is a new record, **not a new prompt line**.

### Room archetypes (also long-term)

"Medieval tavern common room" as a template: typical size, zones (hearth wall, bar wall,
entry wall, seating floor), and a typical inventory. Seeded by hand, then learned from
scenes Bill accepted (see Learning). The archetype gives the solver defaults for
everything the prompt didn't say.

## Medium-term memory: the world, and the session

- **World profile** — per building/world (The Spire's floors, one tavern's rooms):
  style palette, materials, period, dimensions already decided, which wall faces the
  street, Meshy models already paid for (reuse via `data/library/manifest.json`). Read by
  every generation in that world, so the kitchen next door matches the common room.
- **Scene journal** — every run: the prompt, the model's intent output, the solver's
  result and warnings, every review edit as a diff, what was sent to the builder, the
  build result. Replaces `_LAST` (which is lost on restart today). It is WB-018's data and
  WB-019's "like Tuesday's tavern, but…".

## Short-term memory: one generation's working state

The scene in progress, in stages, each call seeing only what it needs:

1. **Intent** (LLM, one call): prompt → inventory + relations + style words, in a
   small GBNF grammar. No coordinates.
2. **Rules** (code): retrieve the records for the types in the intent, plus the
   archetype and the world profile.
3. **Solve** (code): place by zone, wall slots, `count_per` spawning, clear zones and
   spacing; report what couldn't be satisfied ("4 tables don't fit with 1.2 m spacing in
   9 × 7 m: placed 3").
4. **Dress** (LLM, optional, small calls): names and `meshy_prompt` text per type, with
   the world's style words.
5. **Review** (WB-025/026, unchanged): Bill's edits are applied and journaled.

The working state is a single object passed between stages and saved to the journal at
the end, so a failed stage can be retried without starting over.

## Retrieval: only the rules that matter, within a budget

- Types come from the intent output (exact), plus prompt words matched to type
  **aliases** by keyword, plus matched **by meaning** for words the aliases miss
  ("hearth", "settle", "trestle") — Muninn's recall index (`muninn.recall`, `.db`
  store with its FTS5 keyword index; BGE on the CPU, no VRAM).
- The intent prompt carries only the **type vocabulary and relation words** (a short
  list), not the rules. Rules reach the model only when one is semantic and the model
  must honour it ("flank"), and then only for types in this scene, under a fixed cap.

Rough budget, tavern prompt: system ~400 tokens (vocabulary + intent grammar notes),
reply ~400–800 tokens (inventory, no coordinates), against ~1,400 + up to 4,096 today.
To be measured, not assumed (WB-018).

## Learning: rules from Bill's corrections

The journal's edit diffs, aggregated per type and relation:

- Bill moves round tables out of the fireplace zone in 3 of 3 scenes → proposes
  `round_table.avoid fireplace clear_zone ≥ 2.0 m`.
- Bill always deletes the chandelier in low-ceiling rooms → proposes a ceiling-height
  condition on chandelier.
- Bill keeps drawing stools along the bar at ~0.55 m → tightens `stool spaced`.

Proposals, never silent changes: shown in a Rules screen with the evidence (which
scenes, which edits), accepted, edited or dismissed (a dismissed one isn't proposed
again). Accepted rules carry provenance and a strength that grows each time a later
scene confirms them (Muninn's `reinforce` does this for memory items). Precedence stays
the one WB-025 set: **user edits > Bill's rules > catalog > LLM**.

## Walkthrough: the medieval tavern prompt

> *A medieval tavern common room: low beamed ceiling, a big stone fireplace on the far
> wall, a long bar along one side with stools, four round tables with chairs, windows on
> the street side by the front door, barrels behind the bar, sconces on the walls.*

1. **Intent** — `archetype: tavern_common_room; fireplace×1 @far_wall (style: stone,
   big); bar×1 @side_wall; stool×5 along bar; round_table×4 zone floor; chair per
   table; window×2 @street_wall flank door; door×1 @street_wall; barrel×4 behind bar;
   sconce×4 walls; ceiling: low, beams`.
2. **Rules** — fireplace, bar, stool→chair rules, round_table, chair, window, door,
   barrel, sconce (9 records); archetype tavern_common_room; no chandelier (ceiling low).
3. **Solve** — far wall = north: fireplace centred, 1.2 m clear zone. Street wall =
   south: door centred, windows each side ≥ 0.5 m from the door frame. Bar along east,
   0.9 m service gap, barrels in the gap, 5 stools at 0.6 m. Tables on a grid in the
   remaining floor ≥ 1.2 m apart, out of the fireplace zone and the door apron; 4 chairs
   each facing in. Sconces between windows and either side of the fireplace at 1.9 m.
   Warning if the room is too small for all four tables.
4. **Dress** — "stone fireplace with a heavy oak mantel", "dark oak bar", from the
   style words and the world profile.
5. **Review** — Bill drags a table further from the hearth; the journal records it; the
   third time, the rule is proposed.

## What carries over, what changes

- Keeps: schema v1 JSON as the interchange; the catalog (becomes the rule seed); the
  placement passes (become the solver's enforcement layer); the review pipeline; the
  builder.
- Changes: the one-shot "write the whole scene JSON" call becomes intent + solve; prompt
  prose rules move into rule records (`_FIELD_NOTES` shrinks to the vocabulary).
- Muninn: `recall` (type matching, archetype and past-scene lookup), `reinforce` (rule
  strength), `facts.dedupe_facts` (merging near-duplicate rule proposals),
  `context.fit` (budget). Not its conversation summaries or relationships. The vendored
  `engine/budget.py` can import Muninn once the container build provides it.

## Phases

| Phase | What | Measure (WB-018) |
|---|---|---|
| 1 | Rule records as data (seed: catalog + `_FIELD_NOTES` + build.py constants); solver reads them; behaviour unchanged | same placement output on fixtures; prompt tokens down |
| 2 | Two-stage generation: intent grammar + solver (`count_per`, zones, clear zones) | defects per scene (overlap, apron, sliver, floating), tokens, latency |
| 3 | Scene journal + world profile (replaces `_LAST`) | runs survive restarts; reopen any scene |
| 4 | Learned rule proposals from edits + Rules screen | proposals Bill accepts vs dismisses |
| 5 | Archetypes learned from accepted scenes; recall of a past scene as a starting point | first-draft edits per scene |

## Open decisions

- **D-1** Where rule records live: SQLite `data/memory.db` (proposed) vs YAML files in
  the repo (diffable, reviewable in PRs; Bill-authored rules could be both: YAML seed,
  DB for learned).
- **D-2** Does the intent call keep schema v1 output as a fallback path while Phase 2 is
  measured? (Proposed: yes, behind a setting.)
- **D-3** Rule records as part of WB-016's superset schema, or beside it?
- **D-4** Are learned rules per user, per world, or global? (Proposed: per world first,
  promoted to global when they hold across worlds.)

## Out of scope

Multi-room solving (WB-016), Godot round-trip, a database server, per-object LLM
placement.
