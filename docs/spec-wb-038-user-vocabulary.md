# WB-038 Spec — User vocabulary (on-the-fly object types + aliases)

Design: `design-wb-038-user-vocabulary.md`. Scope: the learned rules
layer becomes live user data — author, alias, delete object types at
runtime with no code change. **Deferred until after the beta release.**

## R-1 — Learned layer wiring

- **R-1.1** — Service startup calls `load_rules(learned_dir=
  JOTUNHEIM_USER_ROOT/world-builder/vocabulary)`; the directory may be
  absent (existing never-raises tolerance applies).
- **R-1.2** — One record per file, named `slug(type).yaml`; files are
  plain `records:` YAML documents validated by `RuleRecord` on write.
- **R-1.3** — A user record's `provenance.source` is `"user"`; merge
  order remains seed < bill < learned (a user record may specialize a
  seeded one per-field via the existing patch machinery).

## R-2 — Authoring API

- **R-2.1** — `POST /api/vocabulary` accepts a record payload, validates
  it (type lowercase snake `[a-z0-9_]{1,64}` matching the grammar's `id`
  rule; positive w/h/d; mount anchor in the known anchor set; no `global`
  section), writes the YAML, and returns the merged record.
- **R-2.2** — `PATCH /api/vocabulary/{type}` appends aliases and/or
  patches fields of an existing type (seeded or user); the learned-layer
  file carries the full merged record for that type.
- **R-2.3** — `DELETE /api/vocabulary/{type}` removes the user file and
  refreshes; seeded records return 405 (patch-only).
- **R-2.4** — Validation failures return 400 with the pydantic reason;
  nothing is written on failure.

## R-3 — Cache refresh

- **R-3.1** — Every successful write/delete runs `reset_rules_cache()`
  and rebuilds CATALOG (catalog gains a reset hook mirroring rules').
- **R-3.2** — The next `/api/generate` includes user types in the intent
  prompt's vocabulary line (`type_vocabulary()`) without a restart.

## R-4 — Prompt-to-placement integration

- **R-4.1** — A user-added type is resolvable by the solver
  (`_resolve_type`), bucketable, and enforced by `apply_catalog` with its
  record defaults (primitive mesh, size, mount) — verified end to end
  offline (no LLM: construct the intent directly).
- **R-4.2** — A user alias maps to its target type exactly as seeded
  aliases do (the WB-036 `brazier->torch` alias becomes user data, not a
  code commit).

## R-5 — Places stay code-owned

- **R-5.1** — No API writes `placeKind` vocabulary; places change only
  via a hand-written grammar edit + binding-test update (Grammar Files
  directive).
- **R-5.2** — The record's `mount.anchor` validation accepts only known
  anchors; a user record cannot invent a place.

## R-6 — UI

- **R-6.1** — A Scene-page vocabulary panel lists the merged vocabulary
  (seeded + user, provenance-tagged) with add/edit/delete for user
  records, following the single-edit-surface conventions.
- **R-6.2** — Alias conflicts (a user alias colliding with a different
  seeded type) surface in the UI; seed precedence wins at solve time.

## R-7 — Tests

- **R-7.1** — Offline: learned-layer loading (new type, alias patch,
  bad-file tolerance), cache refresh, end-to-end resolve of a user type
  through `solve_intent` + `apply_catalog` with no LLM.
- **R-7.2** — API: add/patch/delete round trips, 400/405 paths,
  place-invention rejection.
- **R-7.3** — Existing suites stay green (vocabulary-neutral by
  default: no learned dir -> behavior unchanged).

## Acceptance

A-1 (offline): all R-7 tests pass. A-2 (live): via the panel, add
`wood_stove` (aliases: `wood stove`, `stove`) mapping to the fireplace
family and generate a prompt naming a wood stove — the scene places it
and the claims verifier recognizes it; delete it and the same prompt
warns "no rule record".

## Out of scope

`corner` place (separate grammar/solver follow-on), mesh/meshy assets for
user types, Phase 4 memory.db integration, global-constant patching.
