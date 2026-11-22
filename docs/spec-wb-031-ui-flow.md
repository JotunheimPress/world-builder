# Spec — WB-031: UI flow, screens, and scene history

**Design decisions:** Bill, 2026-11-20 (recorded on #18). Layout mimic of
the AI Ecosystem dashboard (ai_ecosystem `stackui.py`). Prerequisite solver
changes from WB-034 follow-ups: opposite-wall rule (fireplaces never share
a wall with a door) and unplaceable-omission (resolver failures omit the
object and surface it) — both spec'd in `task_status_world-builder.md`
(WB-034) and implemented before/with this UI work.

## 1. Layout (R-1)

- **R-1.1** `LayoutConfig` mirrors stack-ui: header toolbar cell, nav
  sidebar cell, main panel cell. The left nav uses `SidebarConfig`
  (collapse button, hash-routed screens, `SidebarHeading`/`SidebarItem`).
- **R-1.2** The **prompt box stays at the top of the main panel and is
  always visible** in every screen; only the content below it switches.
- **R-1.3** Left nav screens: **Scene**, **Plan**, **Confirm**,
  **History** — the flow auto-navigates between them (R-3), and the user
  can also click entries directly.
- **R-1.4** Theme swatches at the **bottom of the left navigation pane**
  (the stack-ui `picker_html` pattern), replacing the seed-row placement.
  *Amended 2026-11-22 (user feedback): the sidebar foot clipped the picker
  (only four of six swatches visible) — the picker now sits at the **far
  right of the header toolbar row** instead.*

## 2. Screens and the automated flow (R-2, R-3)

Flow: prompt → Generate → **Plan** → Apply → **Confirm** → Build →
**History**.

- **R-2.1 Scene screen** (entry): prompt, generation status/notification
  strings, Generate button. On generation completion the app
  **auto-navigates to the Plan screen** with the new scene staged.
- **R-2.2 Plan screen**: the editable 2D plan canvas at full available
  size, the **needs-placement tray** (unplaceable objects, each with an
  **ADD** button that drops the object at a default spot on its wall for
  dragging), and an **Apply** button. Apply runs the current review flow
  (schema → catalog-apply → re-validate) and auto-navigates to Confirm on
  success; failures stay on Plan with the issues shown.
  *Amended 2026-11-22 (user feedback): the plan-screen button is renamed
  **Accept** (tooltip "accept the current scene"); the per-object editor
  keeps its own Apply under the unique id `wb-obj-apply` — the old
  duplicate `wb-apply` id made the editor's handler bind to the
  plan-header button.*
- **R-2.3 Confirm screen**: a **static** (non-editable) plan rendering +
  **read-only** object table for confirmation. Long-term this screen
  shrinks as trust grows ("all decisions should have already been made").
  A **Build** button — same behavior as today's "Send to builder" (validate
  → catalog-apply → inbox → builder watcher), styled as the primary action.
  Build success auto-navigates to History.
- **R-2.4 History screen**: past scenes newest-first (name, timestamp,
  prompt excerpt). Restoring a past scene stages it and **auto-navigates
  to the Plan screen** for editing.

## 3. Scene history persistence (R-4)

- **R-4.1** Every successful generation records the **full payload** to
  `data/scenes_generated/<scene-slug>-<timestamp>.json`: scene, prompt,
  seed, elapsed, generation meta, catalog notes, solver warnings,
  needs-placement list, Fortuna verdicts.
- **R-4.2** Endpoints: `GET /api/scene/history` (list: slug, name,
  timestamp, prompt excerpt), `GET /api/scene/history/{id}` (full payload —
  restore stages it client-side; the resolved map recomputes).
- **R-4.3** Retention: keep the most recent 50 payloads (oldest pruned on
  write); `data/scenes_generated/` is git-ignored state.

## 4. Fortuna visibility (R-5)

- **R-5.1** Second opinions are **background processing**: the user sees
  only notification strings during/after generation (the current flash
  behavior). No dedicated screen, no toolbar button (the manual
  "2nd opinion" toolbar button is removed).
- **R-5.2** Verdicts are recorded in the history payload (R-4.1) for the
  WB-030 D1 trust measurement; the facts/verdict pipeline is unchanged.

## 5. Solver prerequisites (WB-034 follow-ups, implemented with this spec)

- **R-6.1** Opposite-wall rule: the solver never places a fireplace on a
  wall that holds a door — when the intent's wall conflicts, the fireplace
  places on the opposite wall (largest free span via the wall-slot
  allocator).
- **R-6.2** Unplaceable omission: when no feasible spot exists, the object
  is omitted from the scene, recorded in the payload's needs-placement
  list, and surfaced per R-2.2.

## Acceptance

- All suites green; new tests: flow auto-navigation (generate→plan,
  apply→confirm, build→history — browser-side, live-checked), history
  persistence/list/restore, opposite-wall rule, unplaceable omission.
- Live check per Bill: the full flow end to end, prompt always visible,
  Fortuna only as notification strings, history restore into Plan.
