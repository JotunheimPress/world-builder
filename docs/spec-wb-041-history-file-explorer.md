# WB-041 Spec — History-page File Explorer

**Status:** spec, 2026-12-08 · **Design:** `docs/design-wb-041-history-file-explorer.md` ·
**Tracker:** world-builder issue (mirrored on creation) · Owner decisions
recorded below.

**Owner decisions (2026-12-08):** Generate-from-this-definition is a row
action on definition files; previews are multi-phase (text in phase 1,
images later); project-folder deletion is phase 2.

## R-1 — The Files BFF (`appcode/bff/files.py`)

- **R-1.1** `tree()`: lists `~/jotunheimPress/world-builder/` as nested
  items — one node per project folder (badge: artifact count), children
  grouped by kind: Definitions / Maps / Godot builds / Interviews /
  Sources. Each item carries `{id (user-root-relative path), label, kind,
  size, mtime}`. The live `interview.json` is marked `live` (with status
  and turn count); `interview-*.json` archives are marked `archived`;
  drawio `.drawio`+`.png` twins merge into one artifact row (id = the
  `.drawio` path); `godot/scenes/<build-id>/` directories with a
  `scene_001.tscn` are Godot-build rows. Projects sort newest-first;
  leaves sort newest-first within their group.
- **R-1.2** Every path argument is user-root-relative and validated:
  resolved and `is_relative_to`-checked against the root; empty, `..`, or
  escaping paths raise a user-presentable error.
- **R-1.3** `preview(path)`: text kinds (definition, interview, source,
  drawio XML, other text) return the first ~4 KB (utf-8, replacement on
  bad bytes) with a `truncated` flag; binary kinds (`.png`, `.tscn`)
  return `previewable: false` with their kind and size.
- **R-1.4** `delete(path)`: file-level, plus `godot/scenes/<build-id>/`
  directories (a build unit — the one directory deletion in phase 1).
  Refused: the live `interview.json`, the project folder itself, anything
  outside the root, anything that resolves to the root. Deleting a
  `.drawio` artifact deletes its `.png` twin and reports both.
- **R-1.5** Every deletion is logged server-side (path, bytes removed)
  and the response lists exactly what was removed.

### R-2 — The UI: the Your files panel (History screen)

- **R-2.1** The History screen renders a second section, **Your files**,
  below the generation index: one `wapyt.Tree`, `filterable`, project
  nodes with badges, kind groups as intermediate nodes, newest-first.
- **R-2.2** Activating a leaf opens its preview in a pane under the tree
  (text preview, or "binary — N bytes" for non-previewable kinds).
- **R-2.3** Row actions: **Delete** on every deletable row (two-click
  confirm, the Start-over pattern; the live interview has no delete), and
  **Generate from this definition** on definition rows — the chosen
  definition file's prompt goes into the existing pipeline
  (`Creator.definition_prompt` gains an optional file-path form).
- **R-2.4** After any deletion the tree refreshes from the server.

### R-3 — Safety

- **R-3.1** Two-click confirmation on every delete; the confirmation names
  the artifact.
- **R-3.2** The generation index and every `data/` store are untouched by
  all explorer actions — the two stores stay visibly distinct (R-7a's
  screen split exists for this).
- **R-3.3** Deletions are logged with the removed paths.

## R-4 — Validation

- **`tests/test_wb041_files.py`**: tree shape against a fixture user root
  (projects, groups, live/archived marks, png twin merge), preview caps
  and binary refusal, delete semantics (png twin, live-interview refusal,
  build-directory delete, project-root refusal), traversal refusal.
- Browser pass for the tree UX after the slices land.

### R-2a — amendment (owner decisions, live pass 2026-12-08)

- The tree is **fused into the History rows**: each row's title toggles
  the collapsible file listing beneath it (Restore/Delete stay inline and
  visible when collapsed); the standalone Your-files section is gone.
  Only the **newest row per project** carries the tree — older
  generations of the same project stay plain rows.
- Row→folder matching: the row's `built` id against the project's build
  names first, then the normalized project title.
- The **Other files** group is dropped — Godot scaffolding and editor
  cache are machinery, not artifacts. Godot-build rows carry their file
  count; their single delete removes the whole build (already the case).
- Previews open in a **floating overlay** (fixed-position, plain HTML —
  same widget-avoidance as the tree) with **Prev/Next slideshow** over
  the project's files in list order, a position indicator, and the
  delete/generate actions inside.

## Phase 2+ (out of scope now)

Project-folder deletion; PNG/thumbnail previews; drawio restore into the
pane; Godot scene re-import; `data/` store browsing (later #47).
