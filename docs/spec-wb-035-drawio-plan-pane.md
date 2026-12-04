# WB-035 — Draw.io plan pane: scene ⇄ `.drawio` round-trip (spec)

**Design:** `docs/design-wb-035-drawio-plan-pane.md` (D-1..D-6).
**Status:** draft spec, 2026-12-03. Requirements are numbered and testable;
acceptance at the end mirrors the design note's A-1..A-5.

## 1. Scene schema: `map_kind` (R-0)

- **R-0.1** `SceneDescription` gains `map_kind: Literal["indoor", "outdoor"]
  = "indoor"` (default indoor; beta scenes validate unchanged).
- **R-0.2** `map_kind` selects the grid geometry of the plan pane and is
  carried through scene JSON ⇄ `.drawio`; it does not yet alter generation
  or solver behavior (outdoor terrain is out of scope).
- **R-0.3** Schema validation covers the new field; existing fixtures pass
  unmodified (default applies).

## 2. Serializer — scene JSON → `.drawio` (R-1)

- **R-1.1** New module `engine/drawio.py` exposes
  `to_drawio(scene: SceneDescription) -> str` and
  `from_drawio(xml: str, base: SceneDescription) ->
  tuple[SceneDescription, list[ImportWarning]]` — the parser merges the
  edited file **onto the base scene** (R-3.1 merge semantics: transforms
  update, identity is carried by cell ids); no other module writes or
  parses mxGraph XML.
- **R-1.2 (determinism)** `to_drawio` is byte-stable for identical scene
  JSON: fixed element order, no timestamps, no randomness. Cell `id` equals
  the scene JSON object id; every object cell carries `data-kind` metadata
  (mxCell `style` key) naming its catalog kind. Round-trip identity:
  `from_drawio(to_drawio(scene))` yields a scene equal to the input except
  for warnings-free fields.
- **R-1.3 (mapping table)** The full catalog-kind → shape table lives in
  one place in the module (v1 rows per the design note: floor, door,
  window, wall-mounted, round table, rect furniture, chair, light, player
  spawn). Adding a catalog kind without a table row is a test failure.
- **R-1.4 (grid layer)** Every generated file contains a **Grid layer as
  the top layer**: 5-ft squares when `map_kind="indoor"`, 5-ft hexes when
  `map_kind="outdoor"`, at the fixed pitch `GRID_PX_PER_CELL = 100`
  (module constant; drawio default grid 10 px divides it evenly). Grid
  cells cover the room bounds exactly; the layer's geometry derives from
  `room.size` only.
- **R-1.5 (layer stack, revised 2026-12-03 per owner)** — generated layers,
  bottom → top: **Background** (drawio's default layer, left empty at its
  defaults), **Room Boundary** (the floor cell — emitted **locked**),
  **Structural** (door, window, fireplace — part of the wall itself),
  **Floor Decorations** (rug — flat/flush, not the floor), **Furniture**
  (tables, chairs, desks, bookshelves, crates, barrels, plants),
  **Wall Decorations** (sconces, torches, mirrors, paintings — attached to
  the wall but not part of it; the fire object lives here, grouped with its
  sconce), **Ceiling Decorations** (chandeliers), **3D Game Objects**
  (lights and the player spawn — Godot machinery with no printed-map
  presence of their own), **Grid** (topmost overlay, R-1.4). Layer choice
  comes from the kind→layer table; the mount anchor refines it
  (wall-mounted shelf → Wall Decorations, ceiling-hung → Ceiling
  Decorations). Room Boundary emits locked so it cannot be moved or
  selected by accident; lock persistence in the XML is verified live in R-2
  (fallback: re-lock on every export). **User-created layers that reach
  Build are classified**: v1 default treats any unknown layer as decoration
  (no Build semantics, included in print); the Associations step (R-6)
  provides the explicit classification UI. **Addendum (2026-12-03, from
  owner review of the first layered file):** objects with **no catalog
  type** default to the Furniture layer but are emitted with a
  `data-class=unassigned` style marker — the pane highlights them and the
  R-6.2 Accept audit lists them for rule-record assignment. Typed objects
  classify normally (`sconce` → Wall Decorations, `rug` → Floor
  Decorations, …). Never silently classified.
- **R-1.7 (assemblies and associations, owner-directed)** — same-layer
  object clusters (a sconce and its fire) are emitted as **drawio groups**
  labeled with the parent object's name; cross-layer associations (a light
  source ↔ its fixture, chair ↔ table) are emitted as **drawio edges**
  carrying a `data-assoc` attribute (`furniture_set` / `decor_group` /
  `light_of`). Drawio groups are layer-bound, so groups never span layers —
  edges are the cross-layer mechanism. Import reconstructs WB-023
  `parent_id`/`association` and light `parent_id` from both.
- **R-1.8 (wall metadata)** — wall-mounted cells carry `data-wall=<anchor>`
  so import knows which wall the object *means* to be on; when a mounted
  object is dragged to a different wall, the anchor re-derives by
  nearest-wall at import.
- **R-1.9 (resolved inputs)** — the pane always renders the
  **solver-resolved** scene (catalog → placement passes applied *before*
  rendering), never raw generation output; post-edit imports re-run the
  passes in check-only mode (R-3.5).
- **R-1.6 (scale truth)** Object footprints convert real dimensions through
  the single constant `PX_PER_FOOT = GRID_PX_PER_CELL / 5`. A test asserts
  a 5-ft table renders exactly one grid cell wide/tall (indoor).

## 3. Vendored pane (R-2)

- **R-2.1 (self-hosted, no cloud)** The drawio webapp is vendored static
  under `appcode/static/drawio/` (pinned upstream version recorded in a
  `VERSION` note beside it) and served same-origin by `service.py`. A repo
  grep asserts `embed.diagrams.net` and `www.draw.io` appear nowhere under
  `appcode/` or `ui/` (A-4).
- **R-2.2 (embed protocol)** The pane is an iframe driven solely by the
  draw.io embed postMessage protocol: on open, WB posts the current
  `.drawio` XML; on the pane's save/exit, WB receives the edited XML. The
  page never shims drawio internals.
- **R-2.3 (flow position)** The pane replaces the WB-026 canvas at the
  same point in the WB-031 flow (between manifest review and Build). The
  pane shows the *current* scene's plan; regenerating a scene re-renders
  the pane from the new scene JSON.
- **R-2.4 (write-back)** On receiving edited XML: parse (R-3), validate
  against the scene schema, then update `scenestate`. Validation failures
  surface as an explicit error list in the UI; the scene state is never
  partially updated (all-or-nothing per return, per B-4's no-silent-
  corruption rule).

## 4. Parser and the shape library (R-3)

- **R-3.1 (parse)** `from_drawio` maps mxCells → scene JSON through the
  R-1.3 table and the shape library (R-3.2): grid-layer cells are ignored
  as objects (they regenerate), floor cells update `room.size`, object
  cells update transform (x/y from geometry center, yaw from
  `rotation`/geometry), include/exclude from cell visibility.
- **R-3.2 (library)** The shape library is a persistent, version-controlled
  JSON file (`data/drawio_shape_library.json`) mapping drawio shape style →
  catalog kind + footprint convention. It ships **seeded**: for the common
  catalog kinds the closest stock drawio stencil shapes are adopted and
  pinned in the file with their source stencil names.
- **R-3.3 (assignment flow)** A shape the library doesn't cover is shown as
  **unassigned** in the pane UI with an assign control: pick a catalog
  kind, optionally adjust the footprint box (defaulting to the shape's
  bounding geometry). Assigning persists to the library and applies
  immediately; the next round-trip needs no re-assignment.
- **R-3.4 (freehand, open)** v1 freehand handling = the same assignment
  flow with the bounding-box footprint and a required kind pick; automated
  silhouette matching is explicitly deferred (recorded in the design
  note's D-6).
- **R-3.5 (spatial checks, layer-pair aware)** — Off-floor shapes clamp to
  the room with a warning; overlaps are *reported* by running the WB-034
  solver passes in check-only mode — never auto-resolved on import. Checks
  are **layer-pair aware** (owner-directed, 2026-12-03): Wall Decorations ×
  Structural overlap is always a defect (a sconce must never sit on a
  fireplace or window); **3D Game Objects are exempt from overlap
  reporting** — a light source co-located with its fixture is correct, not
  a defect; Furniture × Room Boundary is the wall clamp; Furniture ×
  Furniture stays solver-reported as today.

## 5. Build wiring (R-4)

- **R-4.1** The Build button consumes parsed, schema-valid scene JSON only;
  no mxGraph XML reaches `godot_builder` (D-3).
- **R-4.2** Warnings (clamps, overlaps, unassigned shapes that were skipped)
  do not block the build; schema-invalid scenes do, with the explicit error
  list (WB-008 B-4 contract).

## 6. Retirement and re-scopes (R-5)

- **R-5.1** After A-1 and A-2 pass live, the WB-026 pytincture canvas
  (`appcode/ui/plan_view.py` render/drag/hit-test wiring) is deleted; its
  footprint math is preserved inside `engine/drawio.py`. WB-026's design
  note gains a superseded-by pointer; its issue record stays as history.
- **R-5.1 Amendment (owner, 2026-12-04) — the pane is the single plan-edit
  surface.** The plan screen's alternative object-editing methods are
  retired: the per-object editor, the Advanced JSON editor and the
  Advanced toggle are removed; the object table and detail pane become
  **read-only** (they still show what will build, and row clicks select).
  Rationale: out-of-pane edits could not reach the pane (the owner edited
  a window's sx in the table and the pane never moved), and two competing
  edit surfaces invite drift. Any out-of-pane scene change that remains
  (add-object) reloads the pane via `_review`'s success path, so the pane
  never goes stale. Non-spatial object editing (names, meshy prompts,
  mounts) moves to the R-6 Associations-step design — flagged there.
- **R-5.2 (WB-027 Amendment 1 re-scope)** Implement only the intent-prompt
  completeness rule (Am.1 candidate 1); the repair-trigger candidate is
  dropped. The pane's visibility makes inventory-vs-prompt mismatches
  user-fixable (design note, Retirement section). The room-size warning
  wording fix rides along.
- **R-5.3 (WB-034)** The solver passes gain an exposed check-only mode
  (consumed by R-3.5); their generation role is unchanged.

## 7. The Associations step (R-6, owner-directed 2026-12-03)

The WB-031 flow becomes **Scene → Plan → Associations → Confirm →
History**. The new step sits between plan adjustment and Confirm and owns
three jobs:

- **R-6.1 (association editing)** — on the pane: draw or break
  `data-assoc` edges between cells, pick the association kind
  (furniture_set / decor_group), set distance caps (WB-023 R-5). Edits
  write through to scene JSON via the R-3 import path.
- **R-6.2 (the Accept audit — "extend on the fly")** — on Accept, every
  unknown `data-kind`, unassigned shape, and object behavior with no rule
  record is surfaced for library/rule creation (feeds R-7). Nothing is
  silently defaulted; the user decides what becomes a rule.
- **R-6.3 (new-layer classification)** — layers the user added get
  classified here: mapped onto a known Build layer or marked print-only
  (per R-1.5's unknown-layer default).

## 8. Rule-record library (R-7, owner-directed 2026-12-03)

The R-3.2 shape library grows into **per-kind rule records**: shape mapping
+ placement class (free / **wall_flush** / wall-mounted) + default
footprint + home layer, persisted in the version-controlled library file
and editable from the pane. The catalog and solver consume the same records
— one source of truth, which is what makes "extend on the fly" coherent:
a rule the user teaches the pane is the rule the solver enforces. The
wall-flush placement class (desks, bookcases: long side against the wall)
is a solver placement pass — the solver-side work is recorded as a WB-034
spec amendment and lands with this ticket's R-6/R-7 implementation.

## Acceptance

- **A-1** Fixture scene → `.drawio` renders in the vendored pane matching
  emitted transforms; round-trip identity holds (R-1.2).
- **A-2** Live: drag a table clear of a door in the pane, build, the Godot
  scene honors the new position; schema validation ran on the pane return.
- **A-3** Unknown stock shape and freehand shape both route into the
  assignment flow; assignments persist across round-trips.
- **A-4** No-cloud guarantee: grep for `embed.diagrams.net` under `appcode/`
  and `ui/` returns nothing; the pane works with external interfaces down.
- **A-5** Grid truth: indoor-square and outdoor-hex layers render at the
  fixed 5-ft pitch; footprints sit true on it; hiding the grid shifts
  nothing.
- **A-6** Assemblies and associations round-trip: a sconce+fire group and a
  light↔fixture edge in the pane reconstruct WB-023 parent/association
  links on import; Room Boundary stays locked through a round-trip.

