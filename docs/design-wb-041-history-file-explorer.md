# WB-041 Design — History-page File Explorer

**Status:** design note, 2026-12-08 — owner-directed ("the History-page
File Explorer"). Deferred twice from earlier slices (WB-035, WB-040);
this note scopes it before any spec. Referrers:
`docs/design-user-data-root.md` ("the recommended management surface is
an in-app browser over the user root with transactional index cleanup —
wapyt `Tree` widget + BFF endpoints") and WB-040's closed follow-ups
(definitions and archived interviews need a home; `the-sauce-wench`-style
leftovers).

## Problem

The user data root (`~/jotunheimPress/world-builder/<project>/`) now
accumulates five artifact kinds — drawio map snapshots (`.drawio`+`.png`),
Godot scene exports (`godot/scenes/<build-id>/`), definition files
(`definitions/*.json`), live interview state (`interview.json`) and its
archives (`interview-*.json`), plus source texts
(`interview_sources/*.txt`) — and the only way to see any of it is a host
shell. The History screen lists the *app record* (the
`data/scenes_generated/` index) but not the *user artifacts*, the two
stores are easy to conflate, and cleanup ambiguity (the WB-035
Delete-all lesson) is still unresolved.

## Prior art / facts

- **wapyt `Tree`** exists and is rich: `TreeConfig(filterable=…,
  context_actions=…, badges via TreeItem.badge)`, `set_items` for lazy
  refresh, `on_activate`/`on_select`/`on_action` events (verified against
  the vendored wheel).
- The History screen today renders the generated-scene index only
  (`_render_history`: Restore / per-row Delete / Clear History Index).
- `userdata.py` owns the root resolution (`user_root()`,
  `project_path()`); the BFF already has the `_check_project` guard
  pattern (one path segment, no traversal).
- Per WB-040 R-6.3/`R-7b`: the feature never deletes user data *as a side
  effect*; Start over archives rather than deletes. Explicit
  user-initiated deletion is the explorer's reason to exist — the design
  doc requires it be "explicit about which store it touches".

## Design

**D-1 — Scope: the app's user-root folder, not `data/`.** The explorer
browses `~/jotunheimPress/world-builder/` — one node per project folder,
children per artifact kind. The app-internal stores
(`data/scenes_generated/` index, inbox, failed builds) stay out of the
tree; moving them into the user root remains the later #47 decision, and
the existing generated-scenes list on the History screen keeps covering
them.

**D-2 — Placement: a second section on the History screen.** The screen
gets two stacked panels: the existing **Generation index** (app record,
unchanged) and the new **Your files** explorer (user artifacts). Showing
both on one screen makes the store distinction visible instead of
documented.

**D-3 — The tree.** One `wapyt.Tree`, `filterable`, one node per project
folder (badge: artifact counts), children grouped by kind — *(phase-1
amendment, 2026-12-08: the tree ships as plain collapsible HTML with
click delegation first — the WB-031 lesson is that wapyt widgets mounted
inside hidden screen containers misbehave, and the History screen is one;
swapping to the widget happens once it is proven to mount there)* —
Definitions / Maps (drawio+png pairs as one row) / Godot builds /
Interviews (live `interview.json` shown as "live · N turns", archives as
"archived") / Sources — with `on_activate` opening a preview and per-row
actions. Icons per kind; the live interview node is visually marked and
**has no delete action** (D-6).

**D-4 — Server: `appcode/bff/files.py`.** A Files BFF, holding nothing
between calls: `tree()` (the whole world-builder user root as nested
items: name, kind, size, mtime, badge counts — one call, cheap at
realistic scales), `preview(path)` (first ~4 KB of a text artifact:
definitions, interviews, sources, drawio XML; images are listed, not
previewed), and `delete(path)`. Every path argument is relative to
`userdata.user_root()` and validated against the same traversal guard as
`_check_project` (resolve + `is_relative_to` check) — the tree the UI
shows is the only space the BFF can touch.

**D-5 — Deletion semantics (the WB-035 lesson, made structural).**
- Deletion is per file (a drawio snapshot deletes its `.png` twin — they
  are one artifact) and per archived interview; **the live
  `interview.json` is never deletable from the explorer** (Start over is
  its discard path, and it archives first).
- Project-folder deletion is **phase 2** — it needs the
  live-interview check plus deeper confirmation; phase 1 ships file-level
  only.
- Deleting a definition or archived interview touches only the user
  artifact store; the generation index (`data/`) is untouched by every
  explorer action, and the existing index cleanup stays on the History
  list's own buttons. Each delete response states what was removed.
- Every delete is confirmed (two-click pattern, the Start-over precedent)
  and logged server-side.

**D-6 — Actions phase 1:** preview (text), delete, and **Generate from
this definition** on definition rows (reuses the WB-040 R-7d path — the
definition's prompt goes straight into the pipeline). Restore-from-drawio
(loading a snapshot back into the pane), PNG preview, and Godot-scene
re-import are phase 2 — each needs its own confirmation design and the
pane is the single edit surface today.

**D-7 — No runtime change.** The explorer is read/preview/delete over
files that already exist; `userdata.py` gains nothing. Container rebuild
applies as usual; no schema or grammar work.

## Out of scope (phase 1)

Project-folder deletion; drawio/PNG restore into the pane; Godot scene
re-import; browsing other apps' roots (the Files BFF is
world-builder-scoped by construction); migrating `data/` stores into the
user root (later #47).
