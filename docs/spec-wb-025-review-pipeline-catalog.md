# WB-025 — Scene Review Pipeline, Phase 1: Manifest Editing + Object-Type Catalog

**Status:** spec (approved 2026-11-18; supersedes the draft acceptance in the
design note) — implements `docs/design-wb-025-review-pipeline-catalog.md`
(issue #9).
**Scope:** catalog defaults + canonical mesh axes + manifest editing in the
WB UI. Assemblies and spawned furniture are **explicitly deferred** to a
phase-2 spec (decision D-1 below).

## Decisions (recorded from plan review, 2026-11-18)

- **D-1 — Assemblies and spawned furniture are phase 2.** Phase 1 ships
  per-type defaults, canonical axes, and manifest editing only. Multi-part
  fixtures (fireplace = hearth + fire + logs; chandelier = rod + fixture)
  and table→chairs zone spawning touch the emission path and get their own
  design + spec pass.
- **D-2 — Exclusion of a referenced object is blocked, not cascaded.** If a
  user excludes an object that others reference (`parent_id` children,
  parent-attached lights), the UI refuses and lists the dependents. Explicit
  beats silent.
- **D-3 — Catalog applies at three points, idempotently.** After generation
  (so the UI displays filled values), on every review validation, and on
  send-to-builder. `apply_catalog` fills only *absent* optional fields and
  corrects invariant violations, so re-application is a no-op.

## Architecture

- `engine/catalog.py` — pure, dependency-light registry + `apply_catalog`.
  No I/O, no LLM, no Godot imports (keeps it importable by tests and the
  service in any environment).
- Server-side validation: the WB UI runs in Pyodide (no pydantic), so every
  edit round-trips to `POST /api/scene/review` for schema validation +
  catalog application. The reviewed JSON — not `_LAST` — is what
  send-to-builder submits.
- The schema gains one additive optional field: `SceneObject.type`
  (WB-016 superset rule: additive, never renamed/repurposed).

## Requirements

### R-1 — Catalog registry (`engine/catalog.py`)
Typed frozen-dataclass entries, one per known type, covering the tavern
vocabulary. Per entry:

- `default_scale: (w, h, t)` in meters
- `default_mount: (anchor, relation, height) | None`
- `collision`, `clearance`, `apron` flag (metadata; consumed by the builder
  in phase 2)
- `axes: (width, height, thickness)` — the **canonical axis convention**
  owning the world-aligned-vs-convention ambiguity (185751 window-sliver
  class). The amendment-5 magnitude heuristic stays as fallback for unknown
  types.
- `kind`/`primitive` defaults for UI add-object prefill.

plant`.

### R-2 — `apply_catalog(scene_dict) -> (scene_dict, notes)`
Pure function; idempotent; precedence **user > catalog > LLM**:

- Recognized `type` + absent schema-optional field → fill from catalog
  (`mount`, `clearance`), with a note per fill.
- Recognized `type` + invariant violation → correct, with a note:
  embedded thickness above `EMBEDDED_THICKNESS_MAX` (0.5) clamped;
  wall-mounted entries get the canonical scale reorder (width = max,
  height = mid, thickness = min — matching amendment 5's proven fix).
- Unknown/malformed `type` (or no `type`) → object untouched.
- Never overwrites a present value (user edits and explicit LLM output win).
- Notes are human-readable strings surfaced in the UI and the service
  response.

### R-3 — Schema + prompt + grammar
- `models/schema.py`: additive optional `type: str | None` on `SceneObject`
  (lowercase-id pattern, ≤32 chars).
- **Grammar (hand-written, per the Grammar Files directive — text presented
  for review before commit):** one optional group added to *both*
  `sceneObject` alternatives, reusing the existing `id` rule for the value:

  ```
  ( "," q "type" q ":" id )?
  ```

  appended after the `clearance` group. No new rules, no enum (unknown
  types must reach the catalog layer to exercise the fallback path).
- `engine/prompt_builder.py`: prompt v10 gains one vocabulary line listing
  the exact catalog type words; the rule prose is otherwise untouched.

### R-4 — Service endpoints
- `GET /api/catalog` → `{ok, types: {<type>: {default_scale, default_mount,
  collision, clearance, kind, primitive}}}` — drives UI add-object prefill.
- `POST /api/scene/review` body `{scene: {...}}` → validate through
  `SceneDescription`, then `apply_catalog`, then re-validate →
  `{ok, scene, notes, issues: []}` or `{ok: false, error}` on validation
  failure. `issues` carries schema errors; `notes` carries catalog fills/
  corrections.
- `POST /api/scene/to-builder` accepts optional body `{scene: {...}}`;
  when present: validate + apply_catalog → inbox (and `_LAST` updated so
  outbox naming/polling stays consistent). Empty body keeps the legacy
  `_LAST` behavior for backward compatibility.

### R-5 — Manifest editing in the WB UI (`appcode/wb.py`)
- The generated scene JSON is held as the staging state; the object table
  stays the list view, a detail/edit pane carries the editing.
- Per-object include/exclude (D-2 blocking on referenced objects).
- Inline edits: XZ position, scale, mount height (the fields users actually
  adjust).
- Add-object from the type vocabulary, prefilled from `/api/catalog`
  (unique id auto-slug, schema-capped at 24 objects).
- Every edit POSTs `/api/scene/review`; the response's scene/notes/issues
  drive the live "will build" state.
- Send-to-builder submits the edited JSON (R-4).

### R-6 — Tests
- `tests/test_catalog.py`: registry invariants (unique types, valid
  anchor/relation pairs, axes naming); `apply_catalog` — fill-omitted,
  override-wins, malformed-type fallback, thickness clamp, canonical
  reorder, idempotency (apply twice == apply once).
- Service tests: `/api/catalog`, `/api/scene/review` (valid + invalid
  payloads), `to-builder` with body vs legacy empty body.
- All existing suites green; golden test untouched.

## Acceptance

- **A-1:** R-6 suites green (catalog + service + existing suites).
- **A-2:** Live run in the WB UI — generate, drop an object, add a catalog
  object, nudge a position, send to builder; the built `.tscn` reflects
  every edit. Verified once against the live Kobold backend.

