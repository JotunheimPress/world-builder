# Design — WB-041 phase 2: folder deletion, PNG previews, Godot re-import

**Status:** design note, 2026-12-10 — owner-approved direction (this
conversation: "Proceed with dev-WB041-phase2"). Spec: the phase-2
section of `spec-wb-041-history-file-explorer.md` (amended below).

## Problem

Phase 1 shipped the Files BFF and the fused History tree, but three
gaps remain, one of them user-visible as data loss-shaped confusion:

- **Deleting a History row does not delete its project folder.** The row
  `DELETE` removes only the index entry (`service.py`
  `scene_history_delete`), and the file explorer refuses folders
  (`"folder deletion is phase 2"`). Deleting the API-test scenes left
  **orphan folders** on disk — `stormy-sea-watchtower-20261210` and
  `cliffside-stone-watchtower-with-brazier-20261210` (the latter holding
  two maps and a Godot build) now have no History rows and no path back
  into the app.
- **Image previews don't exist.** `.png` answers `previewable: false`;
  the explorer's floating overlay can only show text.
- **Built scenes can strand.** A Godot build that missed the automated
  outbox→export handoff (watcher downtime — e.g. the empty outbox dir a
  failed build leaves) has no way back into a project; nor does a
  `godot/` folder built outside World Builder.

## Decisions

**D-1 — History-row Delete chains the folder, guarded.** The owner's
mental model ("Delete removes the generated scene from the History index
and removes the underlying folder") becomes the behavior, with one
guard: the folder is removed only when **no other History row still
references it** (rows share a project folder across a lineage). The
delete flow: the row's confirm modal (the generic `_confirm_show`)
states exactly what will be removed — index entry, plus the folder and
its artifact count when it's the last row for that folder; otherwise
index entry only. The folder removal goes through the same checked
deletion as the explorer (traversal-guarded, refuse the live
interview's project while an interview is working in it). Restore-first
nudge: when the row carries a definition, the modal says so.

**D-2 — The explorer gains folder deletion** for project folders (and
therefore orphan cleanup): a row action on the project node with the
confirm modal naming the artifact counts. Same guard as D-1 (a folder a
History row still references is refused with the row count in the
message — delete the rows first). This is what cleans the two orphans
on disk today.

**D-3 — PNG previews are served, not inlined.** A `GET
/api/scene/files/raw?path=…` route (same traversal guard, size cap,
content-type from the extension, `Cache-Control: no-store`) serves
image bytes same-origin; the preview overlay shows an `<img>` for
`image/*`, and drawio `.png` twins render a thumbnail in the tree row.
The JSON `preview` contract is unchanged for text.

**D-4 — Godot re-import has two doors:**
- **Catch-up**: an outbox build (`godot_builder`'s `scenes_outbox/<id>`
  with `scene_001.tscn`) that the watcher never exported can be
  imported into a project's `godot/scenes/<id>/` (the export the
  watcher would have done) and marked `built` on that project's newest
  History row. The explorer offers it on an "unclaimed builds" group;
  the server-side action reuses `userdata.export_build`.
- **Adopt an orphan**: a project folder with no History row gains one,
  minted from its definition snapshot (or, absent one, its scene.json /
  folder name), so the lineage is owned again and can be restored. This
  is the recovery path for the orphans D-1/D-2 will otherwise delete —
  adoption comes first in the UI order.

**D-5 — drawio per-snapshot restore stays out.** History Restore
already reloads the drawio into Plan and the PNG into Confirm; restoring
a *specific older snapshot* from the explorer is a later want, not a
pain today.

## Non-goals

`data/` store browsing (the #47 decision); changing what the watcher
does automatically; any new storage format.
