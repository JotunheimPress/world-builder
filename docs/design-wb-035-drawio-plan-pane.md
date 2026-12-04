# WB-035 — Draw.io plan pane: scene ⇄ `.drawio` round-trip

**Status:** draft design note, 2026-12-03 — awaiting owner approval before
scoping. Supersedes the WB-026 plan-view **canvas implementation** (the
WB-026 design rationale — top-down plan editing between manifest and build —
carries forward; its delivery mechanism changes).

**Origin:** 2026-12-03 session (Bill). The user already thinks in draw.io
(see the hand-drawn tavern plan `docs/room_diagram.drawio`, committed
`b0aa84d`): *"the text prompt is used by the LLM to create a `.drawio`
representation of the scene which is then displayed on the WB web UI, using
Drawio itself, so the user can then validate within a Drawio pane."*

## Purpose

Replace WB-026's custom pytincture canvas with an embedded, **self-hosted
draw.io editor pane**. The scene stays schema-validated scene JSON
end-to-end; `.drawio` XML is an interchange *render* of it, edited in a
mature graphical surface, and converted back before the build. World Builder
is the GM-at-the-table map tool — the pane is also where multi-floor
dungeon/outdoor maps and player-map export will grow from (see Horizon).

## Pipeline

    prompt ──WB-008 (LLM, GBNF)──▶ scene JSON (canonical, schema-validated)
              │                       │
              │                       ├── R-1 serializer ──▶ .drawio XML
              │                       │                        │
              │                       │            drawio pane in WB UI
              │                       │            (vendored static webapp,
              │                       │             iframe + postMessage)
              │                       │                        │ user edits
              │                       ▼                        ▼
              └── solver passes ── initial layout      R-3 parser ──▶ scene JSON
                (WB-027/WB-034, unchanged)                        │
                                                     R-4 Build ──▶ godot_builder
                                                                  (WB-010, unchanged)

Key structural choice (**D-2**): the LLM never writes drawio XML. It keeps
emitting scene JSON through the existing GBNF grammar. `.drawio` files are
produced by a deterministic serializer and consumed by a deterministic
parser, so there is exactly one source of truth and no XML-generating
grammar to maintain (the GBNF-grammar rule: hand-written, small, reviewed).

## Decisions

- **D-1 (no cloud, decided)** — the pane embeds a **vendored static drawio
  webapp** at `appcode/static/drawio/` (same-origin, served by `service.py`
  at `/static/drawio/`). No `embed.diagrams.net`, no `jgraph/drawio`
  container, no external network dependency at runtime. Version-pinned
  in-repo, matching the WB-017 vendored-wheels pattern. The iframe talks to
  the pane exclusively via the draw.io embed postMessage protocol.
- **D-2 (LLM emits scene JSON, not XML, decided)** — see Pipeline.
- **D-3 (convert back to scene JSON, not directly to Godot, decided)** —
  the parser produces canonical scene JSON; the existing WB-010 builder is
  untouched. Drawio XML is interchange, never a build input.
- **D-4 (solver keeps its job, decided)** — WB-027 intent + WB-034 placement
  passes generate the *initial* layout, serialized into the pane. The pane
  is where the user validates and corrects it; the passes stop needing to
  be perfect.
- **D-5 (grid-anchored scale; revised 2026-12-03 from owner input)** — the
  scale constant is defined by the **battle grid, not meters**: indoor maps
  use a **5-ft square grid**, outdoor maps a **5-ft hex grid**. One grid
  cell = a fixed pixel size (proposed 100 px per 5-ft square/hex — a round
  multiple of drawio's default 10-px grid; exact number settled at spec).
  All object footprints are drawn through that same constant, so
  measurements read true off the grid. The grid itself is a dedicated
  **overlay layer at the top of the layer stack** in every generated file
  (drawio's background-grid view setting is not portable; the grid is real
  line geometry on its own layer, so it survives round-trips and can be
  hidden, styled, or included in player-map export). Map kind
  (indoor-square vs outdoor-hex) is a **new scene-schema flag** that picks
  the grid geometry — the first schema change this ticket asks for, and the
  point where the multi-floor horizon starts to touch the schema. Hex
  orientation (pointy- vs flat-top) settles at spec time.
- **D-6 (growing internal shape library; revised 2026-12-03 from owner
  input)** — unknown drawio shapes are **never rejected or skipped**: they
  are routed into an interactive assignment flow and added to a **growing
  internal library** of valid shapes (a persistent, version-controlled
  mapping of drawio shape → catalog kind + footprint). The library is
  **seeded by adopting stock drawio stencil shapes** — for the common
  catalog kinds we "steal" the closest built-in shapes and fix their
  mapping, so day one already has a usable library. **Freehand user-drawn
  shapes are the open complexity**: arbitrary geometry has no natural
  footprint, so the assignment flow for those (trace/silhouette match,
  manual footprint box + semantic label, or a draw-to-catalog prompt) is a
  spec-time decision. Until the library covers a shape, the pane shows it
  as unassigned and build treats it per the warning rules.

## Shape convention (v1, formalized from `docs/room_diagram.drawio`)

| Catalog kind | mxCell shape | Notes |
|---|---|---|
| room floor | rounded rect (`Floor`) | sized from `room.size` (XZ) |
| door | rounded rect, wall-tangent | rotation = wall normal |
| window | `shape=process`, wall-tangent | |
| wall-mounted (sconce, torch…) | `shape=hexagon` | |
| round table | `ellipse`, `aspect=fixed` | diameter = footprint |
| rect table / bed / chest… | plain rect | yaw via mxGeometry `rotation` |
| chair | small `ellipse` | |
| light | small circle, `fillColor` by light kind | |
| player spawn | distinct marker shape | |
| **grid overlay** | line geometry, dedicated top layer | 5-ft squares (indoor) or hexes (outdoor); never an object |

Layers, top to bottom in every generated file: **grid overlay →
wall-mounted → furniture → floor/room** (terrain joins for outdoor maps
later). Every generated cell carries `id` = the scene JSON object id and
`data-kind` style metadata, so the round-trip is identity-stable. The full
mapping table (all catalog kinds, not just the sketch's) is a spec artifact.


## Validation on import (R-3)

Schema validation runs after every pane edit — same contract as WB-026
("this stage only adds a spatial view of what Review 1 manages"). Import
rules: unknown shapes route into the library-assignment flow (per D-6),
off-floor shapes clamp with
a warning, overlaps are *reported* (the solver passes run in
check-only mode post-edit), never silently resolved. Failure produces an
explicit error list in the UI, per WB-008 B-4's no-silent-corruption rule.

## Retirement / impact on existing tickets

- **WB-026 canvas** — retired by this ticket (render math lives on inside
  R-1; drag/hit-test/pytincture wiring is deleted). WB-026's design
  rationale and its issue record stay as history.
- **WB-027 Amendment 1** — re-scope, don't fix: the pane makes
  inventory-vs-prompt mismatches *visible and user-fixable* (drag the
  missing table in). Keep only the cheap intent-prompt completeness rule;
  drop the repair-trigger candidate.
- **WB-034** — unchanged; its passes are the initial-layout generator and
  the check-only validator.
- **WB-002** — the 2D-editor question is answered: draw.io pane for
  planning/validation, Godot for 3D. The `.pack`-back round trip stays a
  separate future ticket.

## Horizon (kept in mind, not in scope)

- **GM-at-the-table maps**: prompts like *"a tavern … two floors, so I will
  need multiple maps"* → draw.io's **page structure maps naturally onto
  multi-room/multi-floor maps**: one page per room — the tavern common
  room, the kitchen, the basement, a bedroom — with the page name carrying
  the room's identity (owner note, 2026-12-03). R-2's pane wiring must not
  preclude this: the v1 beta is single-room, so the pane edits one page of
  a (future) multi-page document, and the Build path must learn
  page-per-room when the schema extension lands. Player-facing map export
  (PDF/PNG/SVG, whole-document or per-page) is **native draw.io
  functionality** — decorating and prettifying the player map happens in
  the tool GMs already know.
- **Drawio-native features worth adopting as they pay off** (the "free
  benefits" watchlist): layers (walls / furniture / lighting on separate
  layers), edges/links between cells (door ↔ room association, chair
  grouped to its table), mxCell attribute metadata, per-kind styles, and
  the native export formats. Any of these can deepen the Godot scene
  (e.g. an edge from door cells to room cells carries adjacency for free)
  — adopt opportunistically, record each adoption in the spec.
- **Icon library** for pretty player maps — later; the convention table
  leaves `style` per kind open for it.

## Out of scope

The multi-room/multi-floor schema extension (the `map_kind` flag itself is
in, per D-5), the icon library, PDF pipeline polish beyond
draw.io's own export, Godot `.pack` round-trip (WB-002 endgame), live 3D
preview, and any cloud-hosted drawio.

## Acceptance (draft)

- A-1: prompt → scene → pane: the generated `.drawio` renders in the
  vendored pane and matches emitted transforms for a fixture scene.
- A-2: pane edit round-trip: drag a table clear of a door in the pane,
  build, and the Godot scene honors the new position; schema validation
  runs on every pane return.
- A-3: unknown shapes: a stock shape not yet mapped and a freehand shape
  both route into the library-assignment flow (D-6) — nothing is silently
  dropped; a library assignment persists and appears on the next round-trip.
- A-4: no network: the pane works with the container's external interfaces
  down (grep-able guarantee: no `embed.diagrams.net` reference anywhere).

## Amendments (2026-12-03, owner-approved)

Post-R-1 owner review of the first generated `.drawio` produced four
decisions, spec'd as R-1.5 (revised), R-1.7, R-1.8, R-1.9, R-3.5
(layer-pair aware), R-6 and R-7:

1. **Nine-layer stack** replaces the v1 four-layer render (Background,
   Room Boundary *locked*, Structural, Floor Decorations, Furniture, Wall
   Decorations, Ceiling Decorations, 3D Game Objects, Grid). Layers exist
   for focus (hide/lock while editing), for safety (Room Boundary locked),
   and as the home of rule classes (Wall Decorations × Structural never
   overlap; 3D Game Objects overlap-exempt — a spot light sitting on its
   sconce is correct). User-created layers reaching Build get classified
   (unknown = decoration by default; explicit classification in the
   Associations step). Lock persistence verified live in R-2.
2. **Assemblies and associations**: drawio groups for same-layer clusters,
   `data-assoc` edges for cross-layer links (groups are layer-bound in
   drawio and cannot span layers) — reconstructing WB-023 links on import.
3. **The Associations step** joins the WB-031 flow (Scene → Plan →
   Associations → Confirm → History): association editing, the Accept
   audit that feeds "extend on the fly" rule creation, and new-layer
   classification.
4. **The shape library becomes per-kind rule records** (shape + placement
   class + footprint + home layer) consumed by catalog and solver as one
   source of truth; wall-flush furniture (desk/bookshelf long side against
   the wall) is a solver placement class (WB-034 amendment noted).
5. **Layer locks + single edit surface (2026-12-04, owner):** Room
   Boundary, Background **and Grid** lock on start; the plan screen's
   alternative object-editing methods (per-object editor, Advanced JSON
   editor, add/edit outside the pane) are retired — the drawio pane is
   the single edit surface for object layout, and any out-of-pane scene
   change reloads the pane. The object table and detail view become
   read-only. Non-spatial object editing (names, meshy prompts, mounts)
   moves to the R-6 Associations-step design.

Also recorded for the Horizon: **print mode vs build mode** — TTRPG print
maps may deliberately include the 3D Game Objects layer (a light source can
enrich an AI-generated map image via Iguana Studio), while build mode only
honors classified Build layers. The pane design must not preclude either.

## Out of scope
- A-5: grid truth: the indoor-square and outdoor-hex grid overlay layers
  render at the fixed 5-ft pixel pitch, object footprints sit true on that
  scale (a 5-ft table spans one grid cell), and hiding the grid layer
  doesn't shift any object.
