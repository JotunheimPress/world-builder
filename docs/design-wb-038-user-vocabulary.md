# WB-038 Design — User vocabulary (on-the-fly object types + aliases)

**Status:** design note, 2026-12-05 — owner-directed ("users will keep
coming up with vocabulary we can't account for; we need a mechanism for
allowing the user to add new vocabulary on-the-fly"). Design only — no
implementation until after the beta release.

## Problem

Prompts routinely name things outside the seeded vocabulary: "braziers",
"wood stove", "corner" as a place. Today each of these is a code change
(seed.yaml edit + rebuild) or silently mis-handles (unknown types skip
with a warning; non-wall places bucket to floor and cluster). The WB-036
live run needed a `brazier->torch` catalog alias committed to code; the
WB-037 live run showed "braziers in the corners" clustering near spawn
because the intent has no `corner` place. Users will keep doing this —
the mechanism must be data, not commits.

## What already exists (finding, 2026-12-05)

- **Layered rules are built and tested**: `load_rules(seed_dir,
  bill_dir, learned_dir)` (`engine/rules.py`) merges YAML layers with
  per-field record patching, never-raises file tolerance, and a
  `reset_rules_cache()` hook. `bill_dir`/`learned_dir` are reserved and
  currently always `None`.
- **CATALOG is derived, not literal**: `engine/catalog.py` builds its
  entries from the merged rule records, so a new record flows through the
  whole chain: records -> CATALOG defaults -> `type_vocabulary()` (the
  intent prompt's vocabulary line) -> solver `_resolve_type` ->
  `apply_catalog` enforcement.
- **The intent grammar already accepts arbitrary types**: `item.type` is
  `id` (`[a-z0-9_]{1,64}`), free-form. Only `placeKind` is a closed
  6-value enum — and that is correct under the hand-written-grammar
  directive (`clinerules` Grammar Files).
- Missing: the `learned_dir` is never wired to a real path; there is no
  authoring UI/API; there is no runtime cache refresh (rules and CATALOG
  snapshot at import).

## Design

**D-1 — Types and aliases are user-extensible at runtime; places are
code-owned.** A new object type is data: a record in the learned layer
flows through every existing consumer with no grammar or solver change.
A new place is grammar + solver semantics (hand-written `placeKind`
edit, binding-test update, solver distribution handling) — a reviewed
code change by design. Making places user-addable would reopen the
runtime-GBNF-generation hole banned by the Grammar Files directive. The
`corner` place is therefore a normal follow-on code change (tracked
separately), not a user-facing vocabulary feature.

**D-2 — The learned layer lives in the user root.** User vocabulary is
written to `JOTUNHEIM_USER_ROOT/world-builder/vocabulary/*.yaml` (one
record per file, `slug(type).yaml`) — durable across container rebuilds
and mounted like the rest of the user data root. Service startup passes
that directory as `learned_dir` to `load_rules`; a missing directory is
tolerated (existing never-raises behavior).

**D-3 — Authoring is a small API + Scene-page panel.** `POST
/api/vocabulary` validates a record against `RuleRecord` (type must be
lowercase snake `[a-z0-9_]{1,64}` matching the grammar's `id` rule,
positive sizes, mount anchor in the known set), then writes the YAML and
refreshes the caches. `PATCH /api/vocabulary/{type}` appends aliases (or
patches fields) for an existing type — user words like `brazier`,
`wood_stove` map to seeded kinds as data. `DELETE` removes a
user-provenance record; seeded records can be patched, never deleted.
Minimal UI: list + add/edit form on the Scene page (WAPI panel
conventions).

**D-4 — Cache refresh is explicit and complete.** After any write,
`reset_rules_cache()` runs AND the CATALOG is rebuilt (catalog currently
snapshots at import; it gains a reset hook mirroring rules'). The next
generate call sees the new vocabulary in its prompt line and placement
rules.

**D-5 — Provenance and precedence stay layered.** User records carry
`provenance.source: "user"`; merge order is seed < bill < learned, so a
user record can specialize a seeded one but the seed remains the
canonical fallback. The existing per-field patching handles the
alias-append case (the learned layer writes the full alias list for that
record).

## Safety

- Record validation on write (never on read — a hand-edited bad file is
  skipped with a warning by the existing loader, never blocks
  generation).
- No grammar, schema, or solver code changes ship with this feature.
- The learned layer never patches `global` constants from the UI (only
  records); constant tuning stays a code-level concern.

## Open questions (for Bill)

1. UI surface: Scene-page panel (proposed) vs a settings page?
2. Should the learned layer eventually merge with Phase 4's
   `data/memory.db` placement memory, or stay separate files?
3. Alias conflicts: if a user alias collides with a different seeded
   type, seed wins and the UI surfaces the conflict — acceptable?

## Out of scope

- `corner` place (grammar + solver change; separate follow-on).
- Mesh/meshy assets for user types (user types are primitives).
- Phase 4 placement-memory integration.
