# WB-025 — Scene Review Pipeline, Phase 1: Manifest Editing + Object-Type Catalog

**Status:** design note (proposed) — spec to follow after review
**Origin:** 2026-11-18 session discussion. One-shot LLM generation has
proven the concept (natural language → walkable Godot scene) but placement
quality depends on deterministic corrections + user intent. A review stage
between generation and builder send lets the user keep the 90% that worked
and fix the 10% that didn't — no GPU round-trip, no re-roll dice.

## Purpose

Insert user-controlled review stages between "Generate scene" and "Send to
builder". The JSON stays the canonical interchange at every stage (schema-v1,
re-validated through `models/schema.py` after every edit — the builder can
always consume whatever the review produces).

## Precedence chain

**User edits > catalog defaults > LLM output.** The catalog provides sane
defaults so the user edits from a working starting point; explicit LLM
values that survive review are honored; user edits win over both.

## Deliverable 1 — Object-type catalog

A plain-Python registry (`engine/catalog.py`), one entry per known type:

```python
CATALOG = {
    "door":      {"scale": (1.2, 2.4, 0.2), "mount": ("wall", "embedded", 0.0),
                  "collision": "box", "apron": True, "priority": 10},
    "window":    {"scale": (1.8, 1.5, 0.15), "mount": ("wall", "embedded", 1.0)},
    "sconce":    {"mount": ("wall", "adjacent", 1.8), "collision": "none",
                  "attached_light": {"kind": "spot", "energy": 1.2,
                                     "color": "#ffddaa"}},
    "fireplace": {"parts": ["hearth", "fire", "logs"],
                  "attached_light": {"kind": "omni", ...}},
    "table":     {"scale": (1.8, 0.8, 1.8), "mount": ("floor", "on"),
                  "seats": 3, "seat_type": "chair", "seat_distance": 1.3},
    ...
}
```

Catalog responsibilities:

- **Per-type defaults:** scale, mount (anchor class/relation/height),
  collision, clearance, apron — filling any schema field the LLM omitted
  or correcting ones that violate the type's invariants.
- **Canonical mesh axes:** the catalog owns the axis convention per type,
  ending the world-aligned-vs-convention ambiguity (the 185751 window-sliver
  defect class).
- **Assemblies (Phase 2):** multi-part fixtures (fireplace = base + hearth
  + fire + logs; chandelier = rod + fixture) and attached lights are
  *code-constructed* from one LLM object — the association/reliability
  problem class disappears rather than being corrected.
- **Spawned furniture:** a table entry declares `seats`/`seat_type`;
  chairs are placed by the zone solver at fixed angular spacing instead of
  being LLM-placed individually.

## Deliverable 2 — Review 1: manifest editing in the WB UI

The existing object table becomes an editable staging list:

- Per-object include/exclude (drop unwanted objects without regenerating)
- Inline edits: position (XZ), scale, mount height — the fields users
  actually adjust
- Add-object from the type vocabulary, pre-filled from the catalog
- Re-validate through the schema on every edit; live "will build" state
- The edited JSON is what "Send to builder" submits (same BFF endpoint)

## What stays with the LLM

- What exists and how many (the creative act)
- Style / `meshy_prompt` text per object
- Semantic placement hints: wall assignments, rough zones, ordering
  (priority), special relations ("windows flanking the fireplace")
- Overrides: explicit values beat catalog defaults ("a tiny gnome door")
- The type vocabulary itself — a word list that grows with room types,
  replacing rule prose

## Out of scope (this ticket)

3D/plan-view editing (WB-026), LLM-assisted edit instructions, Godot
round-trip export, non-tavern room types beyond the initial catalog.

## Acceptance (draft)

- A-1: catalog fallback fills omitted fields; user/LLM overrides win;
  malformed type names fall back to raw LLM output; all suites green
- A-2: live run — generate, drop an object, add a catalog object, nudge a
  position, send to builder; the built scene reflects every edit
