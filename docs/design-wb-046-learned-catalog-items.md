# Design — WB-046: learned catalog items (the survey teaches the catalog)

**Status:** design note, 2026-12-18 — owner-approved direction (this
conversation). Spec next, mirrored to a `type:discussion` issue before
code.
**Related:** WB-040 (guided scene creation), WB-027 phase 4 (the rule
library's `learned` layer), WB-025 (`apply_catalog`), WB-039/WB-044 (the
object library), WB-043 (external interviews), Mythwarden
`wb-scenario-addon` (the guided walk's first client).

## Problem

The interview's Notable objects are free text. Two things then go wrong
for any object the catalog doesn't know:

1. `creator.compile_intent` slugs the phrase into an `IntentItem.type`
   (`_slug`, up to 64 chars — but the schema a learned record must
   survive, `SceneObject.type`, caps at **32** chars, pattern
   `^[a-z0-9_]+$`; keep learned types at <= 32) that **cannot match the
   catalog vocabulary** — the
   solver's `_resolve_type` defers it, and the room comes out bare.
   Live example (2026-12-18, "Inner Sanctum" via Mythwarden): "A single,
   translucent glass sphere containing a swirling galaxy projection"
   produced a definition whose only item was a 64-char slug, and a scene
   with no objects at all.
2. The user has no way to teach the catalog what the thing is, even
   though the builder could build it: geometry is **procedural**
   (`SphereMesh`/`CylinderMesh`/`CubeMesh`/`TorusMesh`/`PrismMesh` from
   the record), and the rule library's loader already accepts a
   **`learned` layer** (per-field merge over seed/bill) with no writer.

While diagnosing this, the owner also caught the intent record lying:
`compile_intent` and `IntentOutput._cap_style` chopped mood/light
strings at 40 characters ("A cool, ethereal glow that suggests floa").
Fixed separately (the chop is gone; styles carry whole sentences up to
`STYLE_MAX = 200`), but it motivated this note: the record must reflect
what was asked and answered.

## Owner decisions (2026-12-18)

- **The survey teaches the catalog — no detour.** Unknown-item
  clarification happens **inside the interview** as ordinary questions in
  the existing ask/answer/SSE stream. Mythwarden's walk (and WB's own
  page) need no new UI format; new questions flow through unchanged.
- **Go deeper is dropped as a button.** Follow-up questions are asked
  automatically whenever the transcript leaves a generation-relevant gap
  (see *Auto-deeper*). What remains is the user's escape hatch:
  **Generate now** stops the questioning and goes straight to the
  definition + generation (`fill_open` unchanged).
- **Learned records live in the user data root** —
  `~/jotunheimPress/world-builder/rules/learned/` — because the growing
  catalog is the user's own data, not app-internal state.
- **Phase-A keeps neutral primitives.** Appearance (translucency, glow,
  tints) is a later extension of the record schema and the builder.
- **Size is inferred, not asked** when it can be: the engine guesses from
  the room's size and the other objects (it must fit without crowding —
  the solver already computes floor/wall need), and the **drawio Plan
  view is the correction surface** — that is why it exists.

## The flow

1. **Detect.** When `objects`/`occupants` settle (status `yours`/`ai`),
   each listed phrase runs through the catalog's resolution
   (`_resolve_type` + aliases). Unmatched phrases are collected.
2. **Ask.** For each unknown item (cap: **3 per interview**; beyond that,
   defaults + needs-placement as today), the interview mints **dynamic
   aspects** — e.g. `item:galaxy_sphere:placement`,
   `item:galaxy_sphere:features` — slotted into the aspect order right
   after Objects, and asks them through the normal ask/answer machinery
   with normal provenance (`yours`).
   The question set is **the record schema turned into a checklist**:
   placement (ceiling / on a table / floating mid-room), what the thing
   is made of and does (composition), anything else the builder needs.
   The LLM phrases the question from the transcript; the checklist keeps
   it generation-relevant. Size is *not* asked (inferred, Plan view
   corrects).
3. **Propose.** When the item's clarification aspects are answered, the
   synthesized record proposal returns **as one more question** — the
   existing answer semantics cover it: **Answer** = add as proposed,
   **You decide** = edit the proposal, **Skip** = don't add.
4. **Learn.** On confirm, the record writes to the learned layer and the
   rules reload — the item's type joins the vocabulary prompt line, the
   solver resolves it, and the object places **in this very generation**.
5. **Reuse.** Future scenes resolve the type via `type` + `aliases`;
   the learned layer merges per-field over seed/bill; records are
   reviewable and deletable data in the user root.

## The learned record

A rule record exactly as `seed.yaml` defines them, plus provenance:

    - type: galaxy_sphere
      aliases: [glass sphere, galaxy orb]
      primitive: SphereMesh            # from the builder's supported set
      size: {w: 0.6, h: 0.6, d: 0.6}   # inferred from room + crowding
      mount: {anchor: floor, relation: on, height: 1.2}
                                           # floor allows ONLY "on";
                                           # walls: embedded/adjacent;
                                           # ceiling: hanging
      collision: none
      provenance: {source: learned, from: "<the description>",
                   created: "<iso>", by: "<jp-auth subject>"}

Only fields the schema already supports (Phase-A: no appearance fields).
Additive-only: a learned record never patches a seed/bill record — a
colliding `type` becomes `type_2` (underscore: `SceneObject.type` is
`^[a-z0-9_]+$`, max 32 chars) or is refused with a clear message. The
type is also the WB-044 icon key, so it must stay a valid file name —
the same pattern guarantees that.

## Auto-deeper (the general rule)

The interview's gap detector is **what the 3D generation needs**: room
dimensions, per-object type/count/placement/size, materials, lights —
the solver's and builder's requirement list, deterministic. After each
answer, the ask step checks that list against the transcript and asks a
follow-up when a relevant gap remains (the LLM phrases it; bounds keep
interviews finite: **≤2 follow-ups per aspect**). The Go deeper button
is removed; **Generate now** is the only way to cut the questioning
short, exactly as before.

## Open questions (for the discussion issue)

- **Learned-dir wiring:** the loader takes `learned_dir`; the container
  needs the user-root path passed (env alongside
  `JOTUNHEIM_USER_ROOT`) and the reload trigger is per-generation
  (the loader is a cheap pure parse — simplest and safest).
- **Multi-user/multi-install:** records are per user root (per machine);
  sharing learned catalogs between installs is out of scope.
- **Vocabulary drift:** a learned type the seed later grows natively —
  seed wins on conflict (patch direction), the learned record's aliases
  still resolve.

## Non-goals

- Appearance fields (translucent/glow/tint) — later record-schema and
  builder work.
- Nested/composed objects ("a galaxy projection *inside* the sphere") —
  the association system's territory.
- `custom_model` asset-backed items.
- A UI for authoring bill-layer rules.

## Governance

Design note (this document) → `type:discussion` issue for Brian's
review → spec (`type:requirement`) → code. The Mythwarden side needs
**no change** for Phase-A: the walk already renders whatever the
interview streams.