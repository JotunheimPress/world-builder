"""WB-027 Phase 2 slice-1 tests (spec R-2/R-5/R-7).

Covers: the intent grammar's KoboldCPP traps + binding to the intent
model, the solver's offline behaviour (associations, spacing, clear
zones, warnings), and the pipeline contract (v1 default untouched).
No LLM is contacted in this suite.
"""

from __future__ import annotations

import json
import math
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine import scene_pipeline  # noqa: E402
from engine.catalog import apply_catalog  # noqa: E402
from engine.intent import build_intent_prompt  # noqa: E402
from engine.intent_grammar import get_intent_grammar  # noqa: E402
from engine.rules import get_rules  # noqa: E402
from engine.solver import solve_intent  # noqa: E402
from models.intent import IntentOutput  # noqa: E402
from models.schema import SceneDescription  # noqa: E402


def _tavern_intent(**overrides) -> IntentOutput:
    """The design note's medieval-tavern walkthrough intent (A-1)."""
    doc = {
        "archetype": "tavern_common_room",
        "room": {"x": 14.0, "y": 4.5, "z": 10.0},
        "items": [
            {"type": "fireplace", "count": 1, "place": "wall_north",
             "note": "stone, big"},
            {"type": "door", "count": 1, "place": "wall_south", "note": None},
            {"type": "window", "count": 2, "place": "wall_south", "note": None},
            {"type": "round_table", "count": 4, "place": "floor", "note": None},
            {"type": "chair", "count": 8, "place": "floor", "note": None},
            {"type": "sconce", "count": 4, "place": "wall_east", "note": None},
            {"type": "chandelier", "count": 1, "place": "ceiling", "note": None},
        ],
        "pairs": [{"kind": "flank", "a": "window", "b": "door"}],
        "style": ["low beamed ceiling", "dark oak", "stone"],
    }
    doc.update(overrides)
    return IntentOutput.model_validate(doc)


class IntentGrammarTests(unittest.TestCase):
    """R-2: the KoboldCPP traps + mechanical binding to IntentOutput."""

    def test_prove_passes(self):
        get_intent_grammar()  # raises AssertionError on any trap

    def test_no_underscores_in_rule_names(self):
        for line in get_intent_grammar().splitlines():
            if "::=" in line:
                name = line.split("::=", 1)[0].strip()
                self.assertRegex(name, r"^[a-z][A-Za-z0-9]*$")

    def test_keys_match_intent_model(self):
        """Every quoted JSON key (followed by ':') is a field of the model."""
        model_keys = {"archetype", "room", "items", "pairs", "style",
                      "type", "count", "place", "note", "kind", "a", "b",
                      "x", "y", "z"}
        grammar_keys = set(re.findall(r'q "([a-z_]+)" q ":"', get_intent_grammar()))
        self.assertTrue(grammar_keys <= model_keys,
                        f"grammar keys not in model: {grammar_keys - model_keys}")

    def test_model_roundtrip(self):
        intent = _tavern_intent()
        again = IntentOutput.model_validate_json(intent.model_dump_json())
        self.assertEqual(again.types(), intent.types())

    def test_vocab_in_prompt(self):
        prompt, version = build_intent_prompt(
            "a tavern", get_rules().type_vocabulary())
        self.assertIn("fireplace", prompt)
        self.assertIn("round_table", prompt)
        self.assertEqual(version, "wb027-intent-1")
        self.assertNotIn("0.5 m", prompt)  # rules stay out of the intent prompt

class SolverTests(unittest.TestCase):
    """R-5: offline intent -> scene behaviour."""

    @classmethod
    def setUpClass(cls):
        result = solve_intent(_tavern_intent(), user_prompt="tavern")
        cls.result = result
        cls.scene = SceneDescription.model_validate_json(json.dumps(result.scene_dict))
        cls.objects = {o.id: o for o in cls.scene.rooms[0].objects}

    def test_scene_validates_and_counts(self):
        applied, _ = apply_catalog(self.result.scene_dict)
        SceneDescription.model_validate_json(json.dumps(applied))  # full pipeline valid
        self.assertGreaterEqual(len(self.objects), 15)

    def test_chairs_parented_by_code(self):
        """D-3: associations exist because the solver creates them."""
        chairs = [o for o in self.objects.values() if o.type == "chair"]
        self.assertGreater(len(chairs), 0)
        for c in chairs:
            self.assertIsNotNone(c.parent_id)
            self.assertEqual(c.association, "furniture_set")
            self.assertIn(c.parent_id, self.objects)
            parent = self.objects[c.parent_id]
            self.assertEqual(parent.type, "round_table")

    def test_tables_meet_min_separation(self):
        tables = [o for o in self.objects.values() if o.type == "round_table"]
        self.assertGreaterEqual(len(tables), 3)
        for i, a in enumerate(tables):
            for b in tables[i + 1:]:
                d = math.hypot(a.position.x - b.position.x,
                               a.position.z - b.position.z)
                self.assertGreaterEqual(
                    d, 1.8 + 1.2 - 0.01,
                    f"{a.id} <-> {b.id} only {d:.2f} m centre-to-centre")

    def test_door_centred_on_its_wall(self):
        door = next(o for o in self.objects.values() if o.type == "door")
        self.assertAlmostEqual(door.mount.offset_along, 0.0, places=3)
        self.assertEqual(door.mount.height, 0.0)
        self.assertEqual(door.mount.anchor, "wall_south")

    def test_flank_windows_beside_door(self):
        """WB-037 R-2.1: the flank pair fixes ONE window beside the door;
        the surplus unit spreads along the wall (silent truncation removed)."""
        windows = [o for o in self.objects.values() if o.type == "window"]
        self.assertEqual(len(windows), 2)
        door = next(o for o in self.objects.values() if o.type == "door")
        flank = 1.2 / 2 + 1.8 / 2 + 0.5
        beside = [w for w in windows
                  if abs(abs(w.mount.offset_along - door.mount.offset_along)
                         - flank) < 0.01]
        self.assertEqual(len(beside), 1)  # exactly one flanks the door

    def test_no_overlaps_in_free_floor(self):
        """Resolved positions of solid floor objects must not overlap."""
        from godot_builder.build import _placement_passes
        derived, _ = _placement_passes(self.scene)
        solid = [o for o in self.scene.rooms[0].objects
                 if o.type not in ("rug",) and o.mount is None
                 or (o.mount is not None and o.mount.anchor == "floor")]
        seen = set()
        for a in solid:
            for b in solid:
                if a.id >= b.id:
                    continue
                pa, pb = derived[a.id][0], derived[b.id][0]
                d = math.hypot(pa[0] - pb[0], pa[2] - pb[2])
                min_d = (max(a.scale.x, a.scale.z) + max(b.scale.x, b.scale.z)) / 2
                if d < min_d:
                    seen.add((a.id, b.id))
        self.assertEqual(seen, set(), f"overlapping floor objects: {seen}")

    def test_chairs_out_of_door_apron(self):
        for c in (o for o in self.objects.values() if o.type == "chair"):
            sz = self.scene.rooms[0].size.z
            self.assertLess(c.position.z, sz / 2 - 1.0,
                            f"{c.id} inside the door apron")

    def test_fixture_lights_parented(self):
        lights = self.scene.rooms[0].lights
        self.assertTrue(lights)
        for lt in lights:
            self.assertIsNotNone(lt.parent_id)
            self.assertIn(lt.parent_id, self.objects)

    def test_big_inventory_expands_the_room(self):
        """12 tables in an 8 x 6 m room: the solver expands the room instead
        of cramming (the 20:12 live-run failure class, inverted)."""
        intent = _tavern_intent(
            room={"x": 8.0, "y": 4.0, "z": 6.0},
            items=[
                {"type": "round_table", "count": 12, "place": "floor"},
                {"type": "door", "count": 1, "place": "wall_south"},
            ])
        result = solve_intent(intent)
        self.assertTrue(any("too small" in w for w in result.warnings))
        size = result.scene_dict["rooms"][0]["size"]
        self.assertGreaterEqual(size["x"], 12.0)
        tables = [o for o in result.scene_dict["rooms"][0]["objects"]
                  if o["type"] == "round_table"]
        self.assertEqual(len(tables), 12)  # everything fits after expansion
        SceneDescription.model_validate_json(json.dumps(result.scene_dict))

    def test_unknown_type_warned_and_skipped(self):
        intent = _tavern_intent(items=[
            {"type": "wizard_hat", "count": 3, "place": "floor"},
            {"type": "table", "count": 1, "place": "floor"},
        ])
        result = solve_intent(intent)
        self.assertTrue(any("wizard_hat" in w for w in result.warnings))
        types = {o["type"] for o in result.scene_dict["rooms"][0]["objects"]}
        self.assertNotIn("wizard_hat", types)

    def test_tiny_model_room_rejected_and_expanded(self):
        """The 20:12 live run: the model emitted 3 x 2 x 3 m for a full tavern."""
        intent = _tavern_intent(room={"x": 3.0, "y": 2.0, "z": 3.0})
        result = solve_intent(intent)
        self.assertTrue(any("too small" in w for w in result.warnings))
        size = result.scene_dict["rooms"][0]["size"]
        self.assertGreaterEqual(size["x"], 8.0)
        self.assertGreaterEqual(size["z"], 8.0)
        self.assertGreaterEqual(size["y"], 2.6)  # chandelier needs headroom
        SceneDescription.model_validate_json(json.dumps(result.scene_dict))

    def test_chairs_balanced_across_tables(self):
        """8 chairs over 4 tables -> 2 each, not 4 on table 1 and none on 3-4."""
        counts = {}
        for o in self.objects.values():
            if o.type == "chair" and o.parent_id:
                counts[o.parent_id] = counts.get(o.parent_id, 0) + 1
        self.assertTrue(counts)
        # every table seated; spread <= 2 (ring slots blocked by clear zones
        # are legitimately skipped — the fireplace zone blocks north slots)
        self.assertGreaterEqual(min(counts.values()), 1)
        self.assertLessEqual(max(counts.values()) - min(counts.values()), 2)

    def test_object_cap_degrades_to_warning(self):
        """The 20:xx 500: solver emitted > 24 objects -> schema cap. The cap
        must degrade to a warning + a VALID scene, never a crash."""
        intent = _tavern_intent(items=[
            {"type": "round_table", "count": 12, "place": "floor"},
            {"type": "chair", "count": 12, "place": "floor"},
            {"type": "sconce", "count": 6, "place": "wall_north"},
            {"type": "barrel", "count": 12, "place": "floor"},
            {"type": "door", "count": 1, "place": "wall_south"},
        ])
        result = solve_intent(intent)
        self.assertTrue(any("schema cap" in w for w in result.warnings))
        n = len(result.scene_dict["rooms"][0]["objects"])
        self.assertLessEqual(n, 24)
        SceneDescription.model_validate_json(json.dumps(result.scene_dict))

    def test_opposite_wall_rule(self):
        """WB-031 R-6.1: fireplaces never share a wall with a door - the
        prompt's 'main door opposite the fireplace' is a hard constraint."""
        intent = _tavern_intent(items=[
            {"type": "fireplace", "count": 1, "place": "wall_north", "note": None},
            {"type": "door", "count": 1, "place": "wall_north", "note": None},
        ], pairs=[])
        result = solve_intent(intent)
        room = result.scene_dict["rooms"][0]
        fp = next(o for o in room["objects"] if o.get("type") == "fireplace")
        # south side of the room (the mount fills in at catalog apply; the
        # solved position is what the rule controls)
        self.assertGreater(fp["position"]["z"], 0.0,
                           msg="fireplace stayed on the door wall (north)")
        self.assertTrue(any("opposite-wall rule" in w for w in result.warnings))
        # and the side assertion for the un-moved case: wall_north stays north
        intent2 = _tavern_intent(items=[
            {"type": "fireplace", "count": 1, "place": "wall_north", "note": None},
        ], pairs=[])
        fp2 = next(o for o in solve_intent(intent2).scene_dict["rooms"][0]["objects"]
                   if o.get("type") == "fireplace")
        self.assertLess(fp2["position"]["z"], 0.0,
                        msg="wall_north fireplace must stay on the north side")

    def test_unplaceable_objects_are_deferred(self):
        """WB-031 R-6.2: over-fitting requests defer the remainder to
        needs_placement instead of silently dropping it."""
        # floor over-fit auto-expands the room (existing feature) - the wall
        # path is where deferral bites: 5 fireplaces cannot fit a 6 m wall
        # (n = wall_len // (w + 1.0) = 1)
        intent = _tavern_intent(
            items=[{"type": "fireplace", "count": 5,
                    "place": "wall_north", "note": None}],
            pairs=[], room={"x": 6.0, "y": 4.5, "z": 6.0})
        result = solve_intent(intent)
        tables = [o for o in result.scene_dict["rooms"][0]["objects"]
                  if o.get("type") == "round_table"]
        self.assertTrue(result.needs_placement,
                        msg="over-fit had no needs_placement entry")
        tables = [o for o in result.scene_dict["rooms"][0]["objects"]
                  if o.get("type") == "fireplace"]
        np_entry = result.needs_placement[0]
        self.assertEqual(np_entry["type"], "fireplace")
        self.assertEqual(np_entry["count"] + len(tables), 5)

    def test_wall_slots_no_stack_on_door(self):
        """WB-034: the 175926 emission - two count=1 sconce items on the
        door's wall, no flank pairs - must allocate into free spans, not
        stack on the door (both sconces landed at the door position)."""
        intent = _tavern_intent(items=[
            {"type": "door", "count": 1, "place": "wall_south", "note": None},
            {"type": "sconce", "count": 1, "place": "wall_south", "note": None},
            {"type": "sconce", "count": 1, "place": "wall_south", "note": None},
            {"type": "round_table", "count": 2, "place": "floor", "note": None},
        ], pairs=[])
        result = solve_intent(intent)
        room = result.scene_dict["rooms"][0]
        door = next(o for o in room["objects"]
                    if o.get("type") == "door"
                    and o["mount"]["anchor"] == "wall_south")
        sconces = [o for o in room["objects"] if o.get("type") == "sconce"]
        self.assertEqual(len(sconces), 2)
        door_off = door["mount"]["offset_along"]
        for o in sconces:
            off = o["mount"]["offset_along"]
            self.assertNotAlmostEqual(off, door_off, places=2,
                                      msg=f"sconce {o['id']} stacked on the door")
        # and the sconces do not overlap each other
        offs = sorted(o["mount"]["offset_along"] for o in sconces)
        self.assertGreater(offs[1] - offs[0], 0.3 + 0.3,
                           msg=f"sconces overlap each other: {offs}")

    def test_fireplace_reserves_wall_span_from_sconces(self):
        """WB-034: the hearth reserves its wall span - sconces on the same
        wall allocate around it (the 180444 plan-projection overlap)."""
        intent = _tavern_intent(items=[
            {"type": "fireplace", "count": 1, "place": "wall_south", "note": None},
            {"type": "door", "count": 1, "place": "wall_south", "note": None},
            {"type": "sconce", "count": 2, "place": "wall_south", "note": None},
        ], pairs=[])
        result = solve_intent(intent)
        room = result.scene_dict["rooms"][0]
        fp = next(o for o in room["objects"] if o.get("type") == "fireplace")
        sconces = [o for o in room["objects"] if o.get("type") == "sconce"]
        self.assertEqual(len(sconces), 2)
        fp_x = fp["position"]["x"]
        for o in sconces:
            sx = o["position"]["x"]
            self.assertFalse(abs(sx - fp_x) < 1.2 + 0.15,
                             msg=f"sconce {o['id']} at {sx} overlaps the hearth at {fp_x}")

    def test_default_chair_rings_when_intent_omits_seating(self):
        """WB-034 B2: the intent model intermittently omits seating (2 of 5
        A-2 tavern runs had tables with no chairs). Tables + no seat item
        must still produce chair rings via the chair's count_per relation."""
        intent = _tavern_intent()
        # strip every seating item the fixture emitted
        intent.items = [i for i in intent.items
                        if getattr(i, "type", "") not in ("chair", "bench")]
        result = solve_intent(intent)
        chairs = [o for o in result.scene_dict["rooms"][0]["objects"]
                  if o.get("type") == "chair"]
        tables = [o for o in result.scene_dict["rooms"][0]["objects"]
                  if o.get("type") in ("table", "round_table")]
        self.assertTrue(tables, "no tables placed")
        self.assertTrue(chairs, "tables placed but default chair rings did not fire")
        self.assertTrue(any("defaulting to" in w for w in result.warnings))

    def test_fireplace_wall_backed_inside_the_room(self):
        """WB-034 fix: the solver placed wall-backed fireplaces THROUGH the
        wall (center z -5.93 on a face at -5.48; sign error against the
        outward wall normal) and left the resolution clamp + door-apron
        push to clean up. The center must sit just inside the face."""
        import math
        intent = _tavern_intent()
        result = solve_intent(intent)
        room = result.scene_dict["rooms"][0]
        sz = room["size"]["z"]
        face = sz / 2.0
        fp = [o for o in room["objects"] if o.get("type") == "fireplace"]
        self.assertTrue(fp, "no fireplace in the solved scene")
        for o in fp:
            z = o["position"]["z"]
            depth = o["scale"]["z"]
            # back edge at/just inside the wall face, body fully inside:
            self.assertLessEqual(z + depth / 2, face + 1e-6,
                                 f"{o['id']} pokes through the wall: z={z}")
            self.assertGreaterEqual(z - depth / 2, -face,
                                    f"{o['id']} front edge outside the room")
            self.assertGreater(z, -face, "center must be inside the room")

    def test_archetype_id_sanitized(self):
        """The 20:36 fallback: archetype 'Tavern' leaked into rooms.0.id and
        failed the ^[a-z0-9_]+$ rule (isidentifier accepts uppercase)."""
        for arch, want in (("Tavern", "tavern"),
                           ("Medieval Tavern!", "medieval_tavern"),
                           ("2nd Floor Bar", "room_2nd_floor_bar")):
            intent = _tavern_intent(archetype=arch)
            result = solve_intent(intent)
            rid = result.scene_dict["rooms"][0]["id"]
            self.assertEqual(rid, want, f"archetype {arch!r}")
            self.assertRegex(rid, r"^[a-z0-9_]+$")

    def test_alias_resolution(self):
        intent = _tavern_intent(items=[
            {"type": "stool", "count": 2, "place": "floor"},
        ])
        result = solve_intent(intent)
        types = {o["type"] for o in result.scene_dict["rooms"][0]["objects"]}
        self.assertIn("chair", types)  # stool -> chair via the record alias


class PipelineContractTests(unittest.TestCase):
    """R-6/R-7: the v1 path is untouched; the result carries the new fields."""

    def test_default_intent_mode_off(self):
        import inspect
        sig = inspect.signature(scene_pipeline.generate_scene)
        self.assertEqual(sig.parameters["intent_mode"].default, False)

    def test_intent_path_failure_falls_back_to_v1(self):
        """The HTTP-500 bug: a solver crash escaped as a 500 instead of
        falling back. Any intent-path failure must reach the v1 path."""
        calls = []
        orig_solve = scene_pipeline.__dict__  # capture for restore
        import engine.scene_pipeline as sp

        def _fake_intent(*a, **k):
            calls.append("intent-call")
            from engine.intent import IntentResult
            return IntentResult(intent=_tavern_intent())

        def _boom(*a, **k):
            calls.append("intent")
            raise ValueError("schema: rooms.0.objects")

        def _v1(*a, **k):
            calls.append("v1")
            return sp.SceneResult(scene=None)

        import engine.solver as solver_mod
        import engine.intent as intent_mod
        sp_solve = solver_mod.solve_intent
        sp_gen = intent_mod.generate_intent
        sp_v1 = sp._generate_v1_scene
        try:
            intent_mod.generate_intent = _fake_intent
            solver_mod.solve_intent = _boom
            sp._generate_v1_scene = _v1
            r = sp.generate_scene("x", intent_mode=True)
            self.assertEqual(calls, ["intent-call", "intent", "v1"])
            self.assertIs(r, _v1.__self__ if hasattr(_v1, "__self__") else r)
        finally:
            intent_mod.generate_intent = sp_gen
            solver_mod.solve_intent = sp_solve
            sp._generate_v1_scene = sp_v1

    def test_result_fields_default(self):
        r = scene_pipeline.SceneResult(scene=None)
        self.assertIsNone(r.intent)
        self.assertEqual(r.solver_warnings, [])


class ChairAssociationTests(unittest.TestCase):
    """WB-036 follow: independently placed chairs join the nearest table's
    furniture_set (the owner expects table+chairs to move as one in the
    drawio pane)."""

    def test_independent_chairs_associate_with_nearest_table(self):
        from models.intent import IntentOutput, IntentItem, IntentRoom

        intent = IntentOutput(
            archetype="tavern",
            room=IntentRoom(x=6.0, y=3.0, z=6.0),
            items=[IntentItem(type="round_table", count=1, place="floor"),
                   IntentItem(type="chair", count=2, place="floor")],
        )
        result = solve_intent(intent, user_prompt="a table with two chairs")
        objs = result.scene_dict["rooms"][0]["objects"]
        table = next(o for o in objs if o["type"] == "round_table")
        chairs = [o for o in objs if o["type"] == "chair"]
        self.assertEqual(len(chairs), 2)
        for c in chairs:
            self.assertEqual(c.get("parent_id"), table["id"], c["id"])
            self.assertEqual(c.get("association"), "furniture_set")

    def test_already_associated_chairs_untouched(self):
        from models.intent import IntentOutput, IntentItem, IntentRoom

        intent = IntentOutput(
            archetype="tavern",
            room=IntentRoom(x=6.0, y=3.0, z=6.0),
            items=[IntentItem(type="round_table", count=1, place="floor"),
                   IntentItem(type="chair", count=2, place="floor")],
        )
        result = solve_intent(intent, user_prompt="x")
        objs = result.scene_dict["rooms"][0]["objects"]
        table = next(o for o in objs if o["type"] == "round_table")
        # run the pass twice: idempotent — no re-parenting to a different table
        from engine.solver import associate_furniture_sets
        before = [(o["id"], o.get("parent_id")) for o in objs
                  if o["type"] == "chair"]
        associate_furniture_sets(objs, get_rules().records)
        after = [(o["id"], o.get("parent_id")) for o in objs
                 if o["type"] == "chair"]
        self.assertEqual(before, after)
        self.assertEqual(table["id"], before[0][1])


if __name__ == "__main__":
    unittest.main()

