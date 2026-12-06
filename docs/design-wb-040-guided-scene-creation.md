# WB-040 Design — Guided scene creation ("Create with AI")

**Status:** design note, 2026-12-06 — owner-directed. NPC Maker's
Create-with-AI interview flow (a series of AI-led questions with
suggested answers, then one button that saves the definition file) is
the shape the owner wants for World Builder. This note adapts that
pattern to scene creation. Design only — spec and implementation are
separate steps.

## Problem

Today a World Builder scene starts from a single free-text prompt and
the model decides everything else. That works for a quick sketch but
gives the user no handle on the decisions that shape a place: what
happens here, how big it is, how it is lit, what deserves mention. NPC
Maker solved the same problem for characters with an interview: the AI
asks about one thing at a time, offers concrete suggestions, records
provenance for every field, and the user saves the result when they are
ready.

## Prior art (npc_maker)

`services/creator.py` + `services/creator_kinds.py` + `models/schema.py`
(Interview / Aspect / AspectState). The parts that carry over:

- A **Kind** defines the thing being created as an ordered list of
  **Aspects** (key, label, hint, required, shape: text / list / choice,
  per-field `invent` flag).
- An **Interview** is persisted JSON: per-aspect **provenance status**
  (`open` / `yours` / `ai` / `source` / `skipped`), the turn-by-turn
  transcript, and a `working` marker so a background step survives a
  dropped stream.
- The loop: the AI asks about **one** aspect and offers 2–3 concrete
  suggested answers; a second model call records what the user's answer
  settles (and may settle side fields it clearly covers); `Skip`,
  **"You decide"**, **"Go deeper"** (optional aspects) and **"Generate
  now"** are explicit buttons.
- **READ_THEN_ASK rule** (npc_maker 2026-12-03, user decision): source
  documents only *fill* fields, grounded against the text; the AI writes
  a field **only when the user asks**. Every field on the review page
  shows who decided it.
- **Generate → review → save**: the kind compiles the definition file, a
  dry-run check shows warnings before saving, and import writes the
  artifact into the project.

What does **not** carry over: npc_maker's kinds (character cards), the
cast/Postgres store, pantheon_web auth, and its UI panels. World Builder
gets its own smaller creator service — the pattern is ported, not the
code.

## Design

**D-1 — The thing being created is a scene definition.** The interview
sits **upstream** of the existing pipeline, not beside it: its output is
the structured scene intent (the same intent shape WB-008's extraction
produces) plus the assembled generation prompt. Everything downstream —
claim verification, the solver, the plan pane, Build — is unchanged.

**D-2 — SceneKind: the aspect list.** Ordered, required first: purpose
(what happens here; what the room is for), size (rough dimensions and
shape), mood (the feeling walking in), light (light sources and time of
day), objects (notable furnishings, each a short phrase), occupants
(who or what is here, doing what), exits (doors and connections),
materials (era, materials, state of repair). Required: purpose, size,
mood, light, objects; optionals: occupants, exits, materials — asked
only after "Go deeper". Shapes are text or list; the list is data (the
npc_maker `Kind` pattern), so it can grow without prompt changes.

**D-3 — Provenance statuses carry over unchanged** (`open`/`yours`/`ai`/
`source`/`skipped`). The review page shows each field with who decided
it — this is what makes "the AI writes only what you ask" trustworthy.

**D-4 — The loop, one question per turn.** `ask` produces one question
about the current aspect plus 2–3 suggested answers grounded in what is
already settled; `record` maps the answer onto fields; `advance` asks
the next required aspect or makes the offer ("Generate now" / "Go
deeper"); `after_source` (a source was added mid-interview) reports what
it settled and never leaves the interview waiting with nothing to press.

**D-5 — The save step.** When the required aspects are covered and the
user presses **Generate now**, the interview compiles the scene intent
JSON and the generation prompt, runs the dry-run check (WB-036's claim
checkers make natural warnings: unnamed rooms, object counts the
catalog doesn't know), and shows the review page. **Save to definition
file** writes it into the project folder (user data root, timestamped,
snapshot convention) and it enters the lineage like the drawio/PNG
artifacts. From there the user proceeds to the existing Confirm flow.

**D-6 — Sources.** The user may paste or upload reference text (module
paragraph, world notes) at start or mid-interview. Digest + fill mark
fields `source` with the document named; nothing is invented from them
(READ_THEN_ASK D-1/D-3).

**D-7 — Grammar.** Two small **hand-written** GBNF files: question JSON
(`{"question", "options"}`) and record JSON (`{"set": {…}}`), bound by
unit tests against the Pydantic models — no runtime schema-driven
generation (the WB-008 lesson). Both are tiny, fixed-shape grammars.

**D-8 — Placement.** A "Create with AI" entry beside the prompt box on
the project page — the direct prompt stays the quick path, the interview
is the deliberate one. The interview is per-project and stored under the
project's folder in the user data root; the `working` marker plus
server-side step persistence means a closed page never loses a step.

**D-9 — Backend discipline.** Question and record calls go through the
existing KoboldCPP client; each step holds the GPU turn (the WB-039
amendment adopts the same lock); the calls are small (a few hundred
tokens each), so an interview costs seconds per question, not minutes.

**D-10 — The interview does not generate the scene itself.** Stopping at
the definition file keeps the AI-led and direct paths symmetric, keeps
the expensive generation step user-triggered, and means the interview
needs no new claims/extraction machinery — it only has to produce a
correct intent document.

## Open questions (for Bill)

1. The aspect list in D-2 — right set? Anything World Builder scenes
   need that it misses (e.g. sounds/smells, treasure, hazards)?
2. Should the interview also start from a source document that settles
   most fields at once (the npc_maker "brief" flow), or is
   mid-interview sources enough for phase 1?
3. After Save, one click starts generation — should Save offer to run
   it immediately, or always stop for review first?
4. Naming: the interview is about places, not characters — "Create with
   AI" is npc_maker's phrase; alternatives: "Describe it with Voluspa",
   "Guided scene".

## Out of scope

Image/portrait generation inside the interview (WB-039 owns images);
interviews that edit an existing scene (phase 2); multi-scene
conversations; NPC/occupant generation beyond naming them in the
intent.