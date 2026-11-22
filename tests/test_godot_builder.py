#!/usr/bin/env python3
"""WB-010 R-7 / A-1: offline unit tests for the godot_builder package.

No Godot binary, no LLM, no network — everything asserts on the emitted
.tscn text or filesystem layout. Run:

    python3 tests/test_godot_builder.py        (verbose: -v)

Covers R-2 (format-3 / load_steps consistency), R-3 (objects, lights,
spawn present with matching transforms), R-4 (collision mapping incl.
``none``), R-5 (custom_model placeholders + wb_meshy_prompt metadata),
R-8 (camera/environment/fill-light globals), R-1 (malformed JSON → no
output), R-6 (watch loop + quarantine), and the Godot 4.7 constraint
that metadata identifiers must be slash-free.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from godot_builder.build import (  # noqa: E402
    AMBIENT_ENERGY,
    BuildError,
    build_json,
    build_scene_text,
    FILL_LIGHT_ENERGY,
    make_scene_id,
    _derive_object_transforms,  # noqa: E402  (WB-022 §4.1 pre-pass)
    _enforce_association_caps,  # noqa: E402  (WB-023 cap pass)
    ASSOCIATION_DEFAULT_CAPS,  # noqa: E402
    _mount_transform,  # noqa: E402  (WB-022 §4 math)
    _placement_passes,  # noqa: E402  (WB-023 amend-3 orchestrator)
    _resolve_overlaps,  # noqa: E402  (WB-022 §4.1 overlap pass)
)
from pydantic import ValidationError  # noqa: E402
from godot_builder.__main__ import main as cli_main  # noqa: E402
from godot_builder.scene_check import (  # noqa: E402
    sync_outbox,
    sync_scene_dir,
)
from godot_builder.emit_tscn import (  # noqa: E402
    TscnBuilder,
    color_from_hex,
    fmt_float,
    sanitize_node_name,
    string_literal,
    transform3d,
    vec3,
)
from godot_builder.watch import process_inbox, watch_inbox  # noqa: E402
from models.schema import Room, SceneDescription, SceneObject  # noqa: E402

FIXTURE_PATH = REPO / "tests" / "wb008_scene_out.json"
FIXTURE_DICT = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
FIXTURE_JSON = FIXTURE_PATH.read_text(encoding="utf-8")
# WB-022 D-4: golden output for the unmounted emission path (regenerated
# 2026-11-17 after the §4.1 containment pass fixed the fixture's three
# through-wall placements). Invariant: mount code must not change this text.
FIXTURE_TEXT_BASELINE = (
    REPO / "tests" / "wb008_scene_out_baseline.tscn"
).read_text(encoding="utf-8")


def _node_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("[node ")]


def _node_blocks(text: str) -> dict[str, str]:
    """Map each node's name -> its full bracket-to-next-bracket block."""
    blocks: dict[str, str] = {}
    parts = re.split(r"(?=^\[node )", text, flags=re.MULTILINE)
    for part in parts:
        m = re.match(r'\[node name="([^"]+)"', part)
        if m:
            blocks[m.group(1)] = part
    return blocks


def _diff_node_blocks(
    baseline: str, current: str
) -> list[tuple[str, str, str]]:
    """(name, baseline_block, current_block) for nodes present in both;
    blocks missing from either side are ignored (node-set changes are
    covered by count-based tests elsewhere)."""
    old, new = _node_blocks(baseline), _node_blocks(current)
    return [
        (name, old[name], new[name])
        for name in old.keys() & new.keys()
    ]


def _sub_resource_types(text: str) -> list[str]:
    return re.findall(r"^\[sub_resource type=\"(\w+)\"", text, re.M)


def _min_object(oid: str = "rug", name: str = "Rug") -> SceneObject:
    """Minimal collision-none object (for light-focused test scenes)."""
    return SceneObject.model_validate({
        "id": oid, "name": name, "kind": "primitive",
        "primitive": "CubeMesh",
        "position": {"x": -3.0, "y": 0.05, "z": 2.0},
        "rotation_deg": {"x": 0.0, "y": 0.0, "z": 0.0},
        "scale": {"x": 1.0, "y": 0.1, "z": 1.0},
        "collision": "none",
    })


def _min_scene(objects, room_size=(12.0, 5.0, 12.0), lights=()):
    """Wrap objects (+optional light dicts) in a minimal valid room."""
    room = Room.model_validate({
        "id": "test_room", "name": "R",
        "size": {"x": room_size[0], "y": room_size[1], "z": room_size[2]},
        "objects": [json.loads(o.model_dump_json()) for o in objects],
        "lights": list(lights),
        "navmesh_hint": {"floor_y": 0.0, "walkable_area": "full_floor"},
    })
    return SceneDescription.model_validate({
        "schema_version": "1",
        "name": "Min Scene",
        "description": "d",
        "rooms": [json.loads(room.model_dump_json())],
        "player_spawn": {"position": {"x": 0, "y": 0, "z": 0},
                         "facing_deg": 0},
    })


class TestEmitPrimitives(unittest.TestCase):
    """emit_tscn primitives must match Godot 4's actual serialization."""

    def test_transform_identity(self) -> None:
        self.assertEqual(
            transform3d((0, 0, 0), (0.0, 0.0, 0.0), (1, 1, 1)),
            "Transform3D(1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)",
        )

    def test_transform_yaw90_matches_godot_rows(self) -> None:
        # Godot serializes the *rows* of basis = Ry(theta) @ diag(scale).
        # emit_tscn snaps trig noise (cos(pi/2) -> 0); mirror that here.
        def snap(v: float) -> float:
            if abs(v) < 1e-9:
                return 0
            if abs(abs(v) - 1) < 1e-9:
                return math.copysign(1, v)
            return v

        theta = math.pi / 2
        sx, sy, sz = 2, 1, 1
        c, s = snap(math.cos(theta)), snap(math.sin(theta))
        expected = (
            f"Transform3D({fmt_float(c * sx)}, 0, {fmt_float(s * sz)}, "
            f"0, {fmt_float(sy)}, 0, "
            f"{fmt_float(-s * sx)}, 0, {fmt_float(c * sz)}, 1, 2, 3)"
        )
        self.assertEqual(
            transform3d((1, 2, 3), (0.0, theta, 0.0), (sx, sy, sz)), expected
        )

    def test_transform_pitch90(self) -> None:
        # Rx(pi/2) @ diag(s): row1 = (0, cos, -sin), row2 = (0, sin, cos).
        self.assertEqual(
            transform3d((0, 0, 0), (math.pi / 2, 0.0, 0.0), (1, 1, 1)),
            "Transform3D(1, 0, 0, 0, 0, -1, 0, 1, 0, 0, 0, 0)",
        )

    def test_fmt_float_shortest(self) -> None:
        self.assertEqual(fmt_float(1.0), "1")
        self.assertEqual(fmt_float(0.5), "0.5")
        self.assertEqual(fmt_float(3.3), "3.3")

    def test_color_from_hex(self) -> None:
        self.assertEqual(color_from_hex("#ffaa33"), "Color(1, 0.666667, 0.2, 1)")

    def test_string_literal_escaping(self) -> None:
        self.assertEqual(
            string_literal('say "hi" \\ done\n'),
            '"say \\"hi\\" \\\\ done\\n"',
        )

    def test_sanitize_node_name(self) -> None:
        # Godot forbids . / : @ " % in node names.
        self.assertEqual(sanitize_node_name('A/B:C@D"E%F'), "A_B_C_D_E_F")
        self.assertEqual(sanitize_node_name("Heavy Wooden Desk"), "Heavy Wooden Desk")

    def test_vec3(self) -> None:
        self.assertEqual(vec3(1, 2.5, 0), "Vector3(1, 2.5, 0)")

    def test_tscn_builder_load_steps_consistent(self) -> None:
        builder = TscnBuilder()
        mat = builder.add_sub_resource("StandardMaterial3D", {"albedo_color": "Color(1, 0, 0, 1)"})
        builder.add_sub_resource("BoxMesh", {"material": mat})
        builder.add_node("Root", "Node3D", None, {})
        builder.add_node("Child", "MeshInstance3D", "Root", {"mesh": mat})
        text = builder.render()
        header = text.splitlines()[0]
        subs = len(_sub_resource_types(text))
        self.assertIn("format=3", header)
        self.assertIn(f"load_steps={subs + 1}", header)
        self.assertEqual(text.endswith("\n"), True)

class TestBuildFixture(unittest.TestCase):
    """Structural assertions on the WB-008 fixture build (R-2..R-5, R-8)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.scene = SceneDescription.model_validate_json(FIXTURE_JSON)
        cls.text = build_scene_text(cls.scene)
        cls.room = cls.scene.rooms[0]

    def _node_block(self, name: str) -> str:
        """Text of the ``[node name="<name>"`` block, up to the next node."""
        start = self.text.index(f'[node name="{name}"')
        nxt = self.text.find("\n[node ", start + 1)
        return self.text[start : nxt if nxt != -1 else len(self.text)]

    def test_r2_header_and_counts(self) -> None:
        header = self.text.splitlines()[0]
        subs = len(_sub_resource_types(self.text))
        self.assertIn("format=3", header)
        self.assertIn(f"load_steps={subs + 1}", header)
        # Node count must match the contents: root + room + floor/walls
        # + R-9 shell collision (floor body+shape, 4 wall bodies+shapes)
        # + per-object tree + lights + the four R-8 globals.
        shell = 1 + 5 + 10  # room node + 5 shell meshes + 10 R-9 collision nodes
        objects = sum(3 if obj.collision != "none" else 1 for obj in self.room.objects)
        expected_nodes = 1 + shell + objects + len(self.room.lights) + 4
        self.assertEqual(len(_node_lines(self.text)), expected_nodes)

    def test_r3_root_and_description(self) -> None:
        self.assertIn('[node name="Wizard\'s Study" type="Node3D"]', self.text)
        self.assertIn("metadata/description", self.text)
        self.assertIn("metadata/wb_navmesh_hint", self.text)
        # Godot 4.7 rejects '/' in metadata identifiers — regression guard.
        self.assertNotIn("metadata/wb/", self.text)

    def test_r3_room_shell_dimensions(self) -> None:
        # Floor PlaneMesh spans size.x x size.z (8.5 x 7.0).
        self.assertIn("Vector2(8.5, 7)", self.text)
        # 4 wall BoxMeshes + one D-2 placeholder per custom_model object.
        custom_models = sum(1 for o in self.room.objects if o.kind == "custom_model")
        self.assertEqual(
            _sub_resource_types(self.text).count("BoxMesh"), 4 + custom_models
        )

    def test_r9_shell_collision(self) -> None:
        """WB-020 R-9: floor + walls get StaticBody3D + BoxShape3D collision."""
        room = self.room
        # Floor slab: size.x × 0.1 × size.z, top face flush with y=0.
        floor_block = self._node_block("FloorCollision")
        self.assertIn('type="StaticBody3D"', floor_block)
        self.assertIn(
            f"transform = {transform3d((0.0, -0.05, 0.0))}", floor_block
        )
        # Every wall gets a collision body at the wall mesh's transform.
        sx, sy, sz = room.size.x, room.size.y, room.size.z
        half_t = 0.05
        expected_walls = {
            "WallNCollision": ((sx, sy, 0.1), (0.0, sy / 2.0, -(sz / 2.0 + half_t))),
            "WallSCollision": ((sx, sy, 0.1), (0.0, sy / 2.0, sz / 2.0 + half_t)),
            "WallECollision": ((0.1, sy, sz), (sx / 2.0 + half_t, sy / 2.0, 0.0)),
            "WallWCollision": ((0.1, sy, sz), (-(sx / 2.0 + half_t), sy / 2.0, 0.0)),
        }
        for body_name, (dims, origin) in expected_walls.items():
            block = self._node_block(body_name)
            self.assertIn('type="StaticBody3D"', block, body_name)
            self.assertIn(f"transform = {transform3d(origin)}", block, body_name)
        # Shape count: 3 object boxes (desk/chair/bookshelf) + 5 shell shapes.
        self.assertEqual(_sub_resource_types(self.text).count("BoxShape3D"), 8)
        # Each collision body has a CollisionShape3D child referencing a shape.
        self.assertEqual(self.text.count('type="CollisionShape3D"'), 5 + 3)

    def _resolved(self) -> dict:
        """Fixture placements exactly as emitted: §4.1 pre-pass + overlap
        resolution (the desk/chair/bookshelf legitimately clamp — the
        WB-010 through-wall carry-forward, fixed deterministically)."""
        room_size = (
            self.scene.rooms[0].size.x,
            self.scene.rooms[0].size.y,
            self.scene.rooms[0].size.z,
        )
        derived = _derive_object_transforms(self.room.objects, room_size)
        _resolve_overlaps(self.room.objects, derived, room_size)
        return derived

    def test_r3_every_object_present_with_transform(self) -> None:
        derived = self._resolved()
        for obj in self.room.objects:
            block = self._node_block(sanitize_node_name(obj.name))
            origin, euler, _ = derived[obj.id]
            expected = transform3d(origin, euler)
            self.assertIn(f"transform = {expected}", block, obj.id)

    def test_object_transforms_are_rotation_only(self) -> None:
        """A-2 finding: node transforms must never carry non-uniform scale —
        every object basis row is a unit vector (pure rotation); scale is
        baked into mesh/shape sizes instead."""
        derived = self._resolved()
        for obj in self.room.objects:
            block = self._node_block(sanitize_node_name(obj.name))
            match = re.search(r"transform = Transform3D\(([^)]*)\)", block)
            assert match is not None
            vals = [float(v) for v in match.group(1).split(",")]
            for row in range(3):
                norm = math.sqrt(sum(vals[row * 3 + c] ** 2 for c in range(3)))
                self.assertAlmostEqual(norm, 1.0, places=6, msg=obj.id)
            origin, _, _ = derived[obj.id]
            self.assertEqual(vals[9:], list(origin))

    def test_object_scale_baked_into_mesh_and_shape(self) -> None:
        """A-2 finding: sizes reflect object scale. D-2 placeholders sized to
        scale; primitive meshes and collision shapes likewise."""
        desk = next(o for o in self.room.objects if o.name == "Heavy Wooden Desk")
        self.assertEqual((desk.scale.x, desk.scale.y, desk.scale.z), (2.5, 0.8, 1.5))
        # D-2 placeholder BoxMesh carries the baked size...
        self.assertIn("size = Vector3(2.5, 0.8, 1.5)", self.text)
        # Shape count: 3 object boxes (desk/chair/bookshelf) + 5 R-9 shell shapes.
        self.assertEqual(_sub_resource_types(self.text).count("BoxShape3D"), 8)
        # Follow the desk child mesh node's ref to its BoxMesh sub-resource.
        child = re.search(
            r'type="MeshInstance3D" parent="\./wizards_study_main/Heavy Wooden Desk"\]\n'
            r"(?:transform = Transform3D\([^)]*\)\n)?mesh = (SubResource\(\"[^\"]+\"\))",
            self.text,
        )
        assert child is not None
        sub_id = child.group(1)[len('SubResource("'):-2]
        sub_start = self.text.index(f"[sub_resource type=\"BoxMesh\" id=\"{sub_id}\"]")
        sub_block = self.text[sub_start:self.text.find("\n[", sub_start + 1)]
        self.assertIn("size = Vector3(2.5, 0.8, 1.5)", sub_block)
        # Primitive object: left sconce cylinder height baked from scale.y.
        sconce = next(o for o in self.room.objects if o.name == "Left Wall Sconce")
        self.assertEqual(sconce.primitive, "CylinderMesh")
        self.assertIn(f"height = {fmt_float(sconce.scale.y)}", self.text)

    def test_spots_aim_at_true_room_center(self) -> None:
        """D-3 regression (A-2 finding): spot forward (-Z axis, read out of
        the emitted basis) must equal the normalized direction toward the
        room center (0, size.y/2, 0) — rooms are centered on the origin."""
        sy = self.room.size.y
        center = (0.0, sy / 2.0, 0.0)
        spots = [light for light in self.room.lights if light.kind == "spot"]
        self.assertEqual(len(spots), 2)
        for light in spots:
            block = self._node_block(sanitize_node_name(light.id))
            match = re.search(r"transform = Transform3D\(([^)]*)\)", block)
            assert match is not None
            vals = [float(v) for v in match.group(1).split(",")]
            forward = (-vals[2], -vals[5], -vals[8])
            target = (
                center[0] - light.position.x,
                center[1] - light.position.y,
                center[2] - light.position.z,
            )
            length = math.sqrt(sum(c * c for c in target))
            target = tuple(c / length for c in target)
            for axis in range(3):
                self.assertAlmostEqual(forward[axis], target[axis], places=6, msg=light.id)


    def test_r3_every_light_present_with_energy_color(self) -> None:
        kinds = {"omni": "OmniLight3D", "spot": "SpotLight3D", "directional": "DirectionalLight3D"}
        for light in self.room.lights:
            block = self._node_block(sanitize_node_name(light.id))
            self.assertIn(f'type="{kinds[light.kind]}"', block)
            self.assertIn(f"light_energy = {fmt_float(light.energy)}", block)
            self.assertIn(f"light_color = {color_from_hex(light.color)}", block)

    def test_r4_collision_mapping(self) -> None:
        types = _sub_resource_types(self.text)
        # desk, chair, bookshelf + 5 R-9 shell shapes (floor + 4 walls)
        self.assertEqual(types.count("BoxShape3D"), 8)
        # collision="none" objects are bare MeshInstance3D, no body (R-4).
        rug = self._node_block("Stone Pattern Rug")
        self.assertIn('type="MeshInstance3D"', rug)
        self.assertNotIn("StaticBody3D", rug)
        self.assertNotIn("CollisionShape3D", rug)

    def test_r5_custom_model_placeholders(self) -> None:
        prompts = [o.meshy_prompt for o in self.room.objects if o.kind == "custom_model"]
        self.assertEqual(len(prompts), 3)
        for prompt in prompts:
            self.assertIn(f"metadata/wb_meshy_prompt = {string_literal(prompt)}", self.text)
        self.assertGreaterEqual(_sub_resource_types(self.text).count("BoxMesh") - 4, 3)

    def test_r8_globals(self) -> None:
        spawn = self.scene.player_spawn
        self.assertIn('[node name="PlayerSpawn" type="Marker3D"', self.text)
        # R-A4: the spawn footprint is cleared out of solids before
        # emission — the emitted transform must match the pass decision.
        _, spawn_override = _placement_passes(self.scene)
        spawn_pt, _moved = spawn_override
        ex, ez = spawn_pt
        spawn_tf = transform3d(
            (ex, spawn.position.y, ez),
            (0.0, math.radians(-spawn.facing_deg), 0.0), (1, 1, 1),
        )
        self.assertIn(f"transform = {spawn_tf}", self._node_block("PlayerSpawn"))
        camera = self._node_block("Camera3D")
        self.assertIn('type="Camera3D"', camera)
        cam_tf = transform3d(
            (ex, spawn.position.y + 1.6, ez),
            (0.0, math.radians(-spawn.facing_deg), 0.0), (1, 1, 1),
        )
        self.assertIn(f"transform = {cam_tf}", camera)
        self.assertIn('type="WorldEnvironment"', self.text)
        self.assertIn("ProceduralSkyMaterial", self.text)
        self.assertIn(f"ambient_light_energy = {fmt_float(AMBIENT_ENERGY)}", self.text)
        fill = self._node_block("wb_fill_light")
        self.assertIn('type="DirectionalLight3D"', fill)
        self.assertIn(f"light_energy = {fmt_float(FILL_LIGHT_ENERGY)}", fill)
        self.assertIn("metadata/wb_builder_generated = true", fill)

class TestBuildJsonLayout(unittest.TestCase):
    """build_json: outbox layout (§3), scene-id format, R-1 no-output-on-fail."""

    def test_scene_id_format(self) -> None:
        arrival = datetime(2026, 11, 13, 1, 2, 3, tzinfo=timezone.utc)
        self.assertEqual(make_scene_id("Wizard's Study", arrival), "wizard-s-study-20261113-010203")

    def test_empty_room_rejected(self) -> None:
        """Degenerate-generation guard: a scene with zero objects must
        fail validation (repair-round trigger), never build an empty
        room. Live defect 2026-11-18: the model emitted a schema-valid
        empty scene in 4.3 s and the UI showed 'generated'."""
        scene = json.loads(FIXTURE_JSON)
        scene["rooms"][0]["objects"] = []
        with self.assertRaises(ValidationError):
            SceneDescription.model_validate(scene)

    def test_build_json_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            scene_dir = build_json(
                FIXTURE_JSON,
                datetime(2026, 11, 13, 5, 6, 7, tzinfo=timezone.utc),
                Path(tmp) / "outbox",
            )
            self.assertEqual(scene_dir.name, "wizard-s-study-20261113-050607")
            tscn = (scene_dir / "scene_001.tscn").read_text(encoding="utf-8")
            self.assertIn("format=3", tscn.splitlines()[0])
            # Provenance copy round-trips to the fixture dict.
            self.assertEqual(
                json.loads((scene_dir / "scene.json").read_text(encoding="utf-8")),
                FIXTURE_DICT,
            )

    def test_r1_malformed_json_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outbox = Path(tmp) / "outbox"
            with self.assertRaises(BuildError):
                build_json('{"bad": 1}', datetime.now(timezone.utc), outbox)
            self.assertFalse(outbox.exists(), "no output dir on failure (R-1)")


class TestCli(unittest.TestCase):
    """CLI exit codes (R-1): malformed → 1 + message; valid → 0 + dir."""

    def test_cli_invalid_file_exits_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("not json at all", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-m", "godot_builder", "build", str(bad)],
                capture_output=True, text=True, cwd=REPO,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("error:", result.stderr)

    def test_cli_valid_file_exits_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, SCENE_OUTBOX=str(Path(tmp) / "outbox"))
            result = subprocess.run(
                [sys.executable, "-m", "godot_builder", "build", str(FIXTURE_PATH)],
                capture_output=True, text=True, cwd=REPO, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            scene_dir = Path(result.stdout.strip())
            self.assertRegex(scene_dir.name, r"^wizard-s-study-\d{8}-\d{6}$")
            self.assertTrue((scene_dir / "scene_001.tscn").exists())


class TestWatch(unittest.TestCase):
    """watch.py: R-6 inbox processing, quarantine, never-crash loop."""

    def test_process_inbox_build_and_quarantine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, failed = root / "in", root / "out", root / "failed"
            inbox.mkdir(); outbox.mkdir()
            (inbox / "scene.json").write_text(FIXTURE_JSON, encoding="utf-8")
            (inbox / "broken.json").write_text("not json", encoding="utf-8")

            results = dict(process_inbox(inbox, outbox, failed))

            self.assertEqual(results["broken.json"], "failed")
            self.assertTrue(results["scene.json"].startswith("built "))
            self.assertEqual(list(inbox.iterdir()), [], "inbox emptied after pass")
            built = list(outbox.iterdir())
            self.assertEqual(len(built), 1)
            self.assertTrue((built[0] / "scene_001.tscn").exists())
            self.assertTrue((built[0] / "scene.json").exists())
            quarantined = list(failed.iterdir())
            self.assertEqual(len(quarantined), 1)
            self.assertEqual(quarantined[0].read_text(encoding="utf-8"), "not json")

    def test_quarantine_collision_safe_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, failed = root / "in", root / "out", root / "failed"
            inbox.mkdir(); outbox.mkdir(); failed.mkdir()
            (failed / "broken.json").write_text("previous", encoding="utf-8")
            (inbox / "broken.json").write_text("new garbage", encoding="utf-8")

            process_inbox(inbox, outbox, failed)

            names = sorted(p.name for p in failed.iterdir())
            self.assertEqual(len(names), 2, "no clobber: timestamped rename")
            self.assertIn("broken.json", names)
            self.assertEqual((failed / "broken.json").read_text(encoding="utf-8"), "previous")

    def test_watch_inbox_stops_and_creates_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls: list[int] = []
            watch_inbox(
                root / "in", root / "out", root / "failed",
                poll_seconds=0.01,
                stop=lambda: calls.append(1) or len(calls) >= 2,
            )
            for name in ("in", "out", "failed"):
                self.assertTrue((root / name).is_dir())


class TestSceneCheckSync(unittest.TestCase):
    """WB-021 Part B — harness sync rules (R-1 copy-only, R-2 idempotent,
    R-4 skip incomplete) and the watcher post-build hook."""

    def setUp(self) -> None:
        self.scene = SceneDescription.model_validate_json(
            (REPO / "tests" / "wb008_scene_out.json").read_text(encoding="utf-8")
        )

    def _build_one(self, outbox: Path, name: str = "Sync Test Room") -> Path:
        payload = json.loads(self.scene.model_dump_json())
        payload["name"] = name
        inbox = outbox.parent / "in"
        inbox.mkdir(parents=True, exist_ok=True)
        src = inbox / "drop.json"
        src.write_text(json.dumps(payload), encoding="utf-8")
        process_inbox(inbox, outbox, outbox.parent / "failed")
        built = sorted(outbox.iterdir())
        return built[0]

    def test_sync_copies_complete_scene(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outbox = Path(tmp) / "outbox"
            outbox.mkdir()
            scene_dir = self._build_one(outbox)
            dest = Path(tmp) / "harness"
            self.assertEqual(sync_scene_dir(scene_dir, dest), "copied")
            synced = dest / "scenes" / scene_dir.name
            self.assertTrue((synced / "scene_001.tscn").is_file())
            self.assertTrue((synced / "scene.json").is_file())
            # R-1: outbox untouched
            self.assertTrue((scene_dir / "scene_001.tscn").is_file())

    def test_sync_idempotent_and_never_clobbers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outbox = Path(tmp) / "outbox"
            outbox.mkdir()
            scene_dir = self._build_one(outbox)
            dest = Path(tmp) / "harness"
            self.assertEqual(sync_scene_dir(scene_dir, dest), "copied")
            marker = dest / "scenes" / scene_dir.name / "marker.txt"
            marker.write_text("local edit")
            self.assertEqual(sync_scene_dir(scene_dir, dest), "skipped")  # R-2
            self.assertEqual(marker.read_text(), "local edit")

    def test_sync_skips_incomplete_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "outbox" / "half-built-20261117-000000"
            stub.mkdir(parents=True)
            dest = Path(tmp) / "harness"
            self.assertEqual(sync_scene_dir(stub, dest), "invalid")  # R-4
            self.assertFalse((dest / "scenes" / stub.name).exists())

    def test_sync_outbox_backfills_all(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outbox = Path(tmp) / "outbox"
            outbox.mkdir()
            self._build_one(outbox, "Room One")
            self._build_one(outbox, "Room Two")
            dest = Path(tmp) / "harness"
            results = sync_outbox(outbox, dest)
            self.assertEqual(sorted(results.values()), ["copied", "copied"])
            self.assertEqual(len(list((dest / "scenes").iterdir())), 2)
            # second pass: all skipped
            self.assertEqual(sorted(sync_outbox(outbox, dest).values()), ["skipped", "skipped"])

    def test_watcher_syncs_after_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox = root / "in"
            inbox.mkdir()
            outbox = root / "outbox"
            harness = root / "harness"
            payload = json.loads(self.scene.model_dump_json())
            (inbox / "drop.json").write_text(json.dumps(payload), encoding="utf-8")
            results = process_inbox(inbox, outbox, root / "failed", sync_dir=harness)
            self.assertTrue(results[0][1].startswith("built "))
            synced = list((harness / "scenes").iterdir())
            self.assertEqual(len(synced), 1)
            self.assertTrue((synced[0] / "scene_001.tscn").is_file())

    def test_sync_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outbox = Path(tmp) / "outbox"
            outbox.mkdir()
            self._build_one(outbox, "Cli Room")
            harness = Path(tmp) / "harness"
            with patch.dict(
                "os.environ",
                {"SCENE_OUTBOX": str(outbox), "SCENE_CHECK_DIR": str(harness)},
            ):
                self.assertEqual(cli_main(["sync"]), 0)
            self.assertEqual(
                len(list((harness / "scenes").iterdir())), 1,
            )


class TestMountMath(unittest.TestCase):
    """WB-022 §4: mounted objects derive position/rotation from room geometry."""

    ROOM = (8.0, 3.0, 6.0)  # sx, sy, sz

    def _object(self, anchor: str, relation: str, scale, **mount) -> SceneObject:
        raw = {
            "id": f"m_{anchor}",
            "name": "Mounted Thing",
            "kind": "primitive",
            "primitive": "CubeMesh",
            "position": {"x": 99.0, "y": 99.0, "z": 99.0},  # overridden
            "rotation_deg": {"x": 45.0, "y": 45.0, "z": 45.0},  # overridden
            "scale": scale,
            "collision": "none",
            "mount": {"anchor": anchor, "relation": relation, **mount},
        }
        return SceneObject.model_validate(raw)

    def _text(self, obj: SceneObject) -> str:
        room = Room.model_validate(
            {
                "id": "test_room",
                "name": "R",
                "size": {"x": self.ROOM[0], "y": self.ROOM[1], "z": self.ROOM[2]},
                "objects": [json.loads(obj.model_dump_json())],
                "lights": [],
                "navmesh_hint": {"floor_y": 0.0, "walkable_area": "full_floor"},
            }
        )
        return build_scene_text(
            SceneDescription.model_validate(
                {
                    "schema_version": "1",
                    "name": "Mount Test",
                    "description": "d",
                    "rooms": [json.loads(room.model_dump_json())],
                    "player_spawn": {"position": {"x": 0, "y": 0, "z": 0},
                                     "facing_deg": 0},
                }
            )
        )

    def _origin_of(self, text: str) -> tuple[float, float, float]:
        # Godot format-3: transform = Transform3D(11 floats..., ox, oy, oz)
        m = re.search(r"transform = Transform3D\(([^)]+)\)", text)
        assert m, "no transform in emitted scene"
        vals = [float(v) for v in m.group(1).split(", ")]
        assert len(vals) == 12, f"unexpected Transform3D arity: {len(vals)}"
        return vals[9], vals[10], vals[11]

    def _object_text_only(self, text: str, name: str) -> str:
        """Isolate the emitted block for one object node (name → next node)."""
        start = text.index(f'node name="{name}')
        nxt = text.find("[node", start + 1)
        return text[start:nxt if nxt != -1 else len(text)]

    def test_embedded_straddles_boundary_plane(self) -> None:
        # window on west wall: x = -sx/2 (embedded), z = offset
        obj = self._object("wall_west", "embedded", {"x": 2.0, "y": 1.0, "z": 0.2},
                           offset_along=-1.5, height=1.0)
        x, y, z = self._origin_of(
            self._object_text_only(self._text(obj), "Mounted Thing"))
        self.assertAlmostEqual(x, -self.ROOM[0] / 2.0, places=6)
        self.assertAlmostEqual(z, -1.5, places=6)
        self.assertAlmostEqual(y, 1.0 + 1.0 / 2.0, places=6)  # sill + h/2

    def test_embedded_east_gets_positive_x(self) -> None:
        # regression: east/west sign swap in _MOUNT_WALLS (WB-022 step 3)
        obj = self._object("wall_east", "embedded", {"x": 2.0, "y": 1.0, "z": 0.2},
                           offset_along=1.5, height=1.0)
        x, _, z = self._origin_of(
            self._object_text_only(self._text(obj), "Mounted Thing"))
        self.assertAlmostEqual(x, self.ROOM[0] / 2.0, places=6)
        self.assertAlmostEqual(z, 1.5, places=6)

    def test_embedded_north_south_planes(self) -> None:
        north = self._object("wall_north", "embedded", {"x": 1.0, "y": 1.0, "z": 0.2},
                             offset_along=-2.0, height=1.0)
        x, _, z = self._origin_of(
            self._object_text_only(self._text(north), "Mounted Thing"))
        self.assertAlmostEqual(z, -self.ROOM[2] / 2.0, places=6)
        self.assertAlmostEqual(x, -2.0, places=6)
        south = self._object("wall_south", "embedded", {"x": 1.0, "y": 1.0, "z": 0.2},
                             offset_along=2.0, height=1.0)
        x, _, z = self._origin_of(
            self._object_text_only(self._text(south), "Mounted Thing"))
        self.assertAlmostEqual(z, self.ROOM[2] / 2.0, places=6)
        self.assertAlmostEqual(x, 2.0, places=6)

    def test_adjacent_sits_flush_inside(self) -> None:
        # painting on south wall: z = sz/2 - t/2, thickness faces the room
        obj = self._object("wall_south", "adjacent", {"x": 1.0, "y": 0.8, "z": 0.1},
                           offset_along=0.0, height=1.5)
        x, y, z = self._origin_of(
            self._object_text_only(self._text(obj), "Mounted Thing"))
        self.assertAlmostEqual(x, 0.0, places=6)
        self.assertAlmostEqual(z, self.ROOM[2] / 2.0 - 0.1 / 2.0, places=6)
        self.assertAlmostEqual(y, 1.5 + 0.8 / 2.0, places=6)

    def test_wall_yaw_faces_interior(self) -> None:
        from godot_builder.emit_tscn import transform3d as t3
        for anchor, yaw in (("wall_north", 180.0), ("wall_south", 0.0),
                            ("wall_east", 90.0), ("wall_west", 270.0)):
            obj = self._object(anchor, "adjacent", {"x": 1, "y": 1, "z": 0.1})
            origin, euler, _ = _mount_transform(obj, self.ROOM)
            expect = t3(origin, (0.0, math.radians(yaw), 0.0))
            got = t3(origin, euler)
            self.assertEqual(got, expect, f"{anchor} yaw mismatch")

    def test_floor_and_ceiling_derive_y_only(self) -> None:
        floor_obj = self._object("floor", "on", {"x": 1, "y": 0.5, "z": 1})
        origin, euler, _ = _mount_transform(floor_obj, self.ROOM)
        self.assertAlmostEqual(origin[1], 0.25, places=6)
        self.assertEqual(origin[0], floor_obj.position.x)
        self.assertNotEqual(euler[1], 0.0)  # keeps the LLM's yaw
        ceil_obj = self._object("ceiling", "hanging", {"x": 0.3, "y": 0.4, "z": 0.3},
                                height=0.5)
        origin, _, _ = _mount_transform(ceil_obj, self.ROOM)
        self.assertAlmostEqual(origin[1], self.ROOM[1] - 0.5 - 0.4 / 2.0, places=6)

    def test_clamp_warnings(self) -> None:
        # offset pushes a 2 m window past the 6 m wall span: clamped, warns
        wide = self._object("wall_west", "embedded", {"x": 2, "y": 1, "z": 0.2},
                            offset_along=5.0, height=1.0)
        _, _, warns = _mount_transform(wide, self.ROOM)
        self.assertTrue(any("offset_along" in w for w in warns))
        # sill+height above the 3 m ceiling: clamped, warns
        tall = self._object("wall_east", "embedded", {"x": 1, "y": 2, "z": 0.2},
                            offset_along=0.0, height=2.5)
        origin, _, warns = _mount_transform(tall, self.ROOM)
        self.assertTrue(any("ceiling" in w for w in warns))
        self.assertAlmostEqual(origin[1], self.ROOM[1] - 1.0, places=6)

    def test_unmounted_fixture_unchanged(self) -> None:
        """D-4 back-compat, amended: the mount + clearance code must not
        alter unmounted emission EXCEPT where the §4.1 resolver legitimately
        corrects containment violations. Golden baseline = the PRE-resolver
        builder output (regenerated 2026-11-17 from the amendment-1 builder
        via `git show`); current output must differ from it only in the
        known-corrected node transforms. Any other drift fails here."""
        scene = SceneDescription.model_validate_json(FIXTURE_JSON)
        current = build_scene_text(scene)
        known_corrections = {
            "Heavy Wooden Desk",   # z 2.5 -> clamped inside south shell
            "Custom Carved Chair",  # z -3.5 -> clamped inside north shell
            "Giant Bookshelf",     # x 3.8 -> clamped inside east shell
            # R-A4: bookshelf (clamped to x 2.25, half 2.0 + clearance)
            # overlaps the 0.4 m spawn capsule at origin, so the spawn
            # relocates one ring step to (-0.25, 0) — and the R-8 camera
            # rides the spawn marker.
            "PlayerSpawn",
            "Camera3D",
            # Amendment 4: explicit light ranges (omni/spot default 5 m
            # made the fixture's sconce pools invisible) — range props on
            # the three fixture lights, geometry untouched.
            "light_main_ambient",
            "light_sconce_left",
            "light_sconce_right",
        }
        changed = {
            name
            for name, old, new in _diff_node_blocks(
                FIXTURE_TEXT_BASELINE, current
            )
            if old != new
        }
        self.assertEqual(
            changed,
            known_corrections,
            "unmounted emission drifted beyond the known containment "
            "corrections — update the golden or fix the builder",
        )


class TestResolveOverlaps(unittest.TestCase):
    """§4.1 amendment: solids never interpenetrate each other or the shell.

    Movers = unmounted or floor-mounted solids; wall/ceiling mounts push
    but never move; ``collision="none"`` decor is exempt; pushes only fire
    when Y intervals overlap AND both XZ axes overlap (the and→or regression
    caught two objects 6 m apart being shoved together)."""

    def _obj(self, oid, name, x, y, z, sx, sy, sz, *, yaw=0.0,
             collision="box", mount=None):
        return SceneObject.model_validate({
            "id": oid, "name": name, "kind": "primitive",
            "primitive": "CubeMesh",
            "position": {"x": x, "y": y, "z": z},
            "rotation_deg": {"x": 0.0, "y": yaw, "z": 0.0},
            "scale": {"x": sx, "y": sy, "z": sz},
            "collision": collision,
            **({"mount": mount} if mount else {}),
        })

    def _run(self, objects, room=(8.5, 3.5, 7.0)):
        derived = _derive_object_transforms(objects, room)
        _resolve_overlaps(objects, derived, room)
        return derived

    def _mount_obj(self, oid, name, anchor, relation, sx, sy, sz,
                   offset=0.0, height=1.0):
        return self._obj(oid, name, 0.0, 1.0, 0.0, sx, sy, sz,
                         collision="none",
                         mount={"anchor": anchor, "relation": relation,
                                "offset_along": offset, "height": height})

    def test_later_listed_pushed_out_of_table(self) -> None:
        table = self._obj("table", "Table", 0, 0.4, 0, 2.0, 0.8, 1.2)
        chair = self._obj("chair", "Chair", 0.2, 0.3, 0.1, 0.6, 0.6, 0.6)
        d = self._run([table, chair])
        tx, tz = d["table"][0][0], d["table"][0][2]
        cx, cz = d["chair"][0][0], d["chair"][0][2]
        px = (1.0 + 0.3) - abs(cx - tx)
        pz = (0.6 + 0.3) - abs(cz - tz)
        self.assertTrue(px <= 1e-9 or pz <= 1e-9, (px, pz))
        self.assertIn("pushed out of", d["chair"][2][0])

    def test_earlier_listed_never_moves(self) -> None:
        table = self._obj("table", "Table", 0, 0.4, 0, 2.0, 0.8, 1.2)
        chair = self._obj("chair", "Chair", 0.2, 0.3, 0.1, 0.6, 0.6, 0.6)
        d = self._run([table, chair])
        self.assertEqual(d["table"][0], (0.0, 0.4, 0.0))

    def test_far_apart_objects_not_pushed(self) -> None:
        """Regression: separation on one XZ axis must skip the pair even
        when the other axis band overlaps (the and→or bug)."""
        desk = self._obj("desk", "Desk", 0, 0.4, 2.5, 2.5, 0.8, 1.5, yaw=90.0)
        chair = self._obj("chair", "Chair", 0, 0.3, -3.5, 0.9, 0.6, 1.1,
                          yaw=270.0)
        d = self._run([desk, chair])
        self.assertEqual([w for w in d["chair"][2] if "pushed" in w], [])

    def test_height_separated_objects_not_pushed(self) -> None:
        low = self._obj("low", "Low", 0, 0.3, 0, 1.0, 0.6, 1.0)
        high = self._obj("high", "High", 0.2, 2.5, 0.2, 1.0, 0.6, 1.0)
        d = self._run([low, high])
        self.assertEqual([w for w in d["high"][2] if "pushed" in w], [])
        self.assertEqual([w for w in d["low"][2] if "pushed" in w], [])

    def test_collision_none_exempt(self) -> None:
        solid = self._obj("solid", "Solid", 0, 0.4, 0, 2.0, 0.8, 1.2)
        rug = self._obj("rug", "Rug", 0.1, 0.02, 0.1, 3.0, 0.04, 3.0,
                        collision="none")
        d = self._run([solid, rug])
        self.assertEqual(d["rug"][0], (0.1, 0.02, 0.1))
        self.assertEqual(d["solid"][0], (0.0, 0.4, 0.0))

    def test_wall_mount_pushes_but_never_moves(self) -> None:
        window = self._mount_obj("window", "Window", "wall_east", "embedded",
                                 1.5, 1.2, 0.15, height=1.4)
        chair = self._obj("chair", "Chair", 3.2, 0.3, 0.0, 0.6, 0.6, 0.6)
        d = self._run([window, chair])
        wx = d["window"][0][0]
        self.assertAlmostEqual(wx, 4.25, places=6)  # origin ON the plane;
        # the 0.15-thick mesh then straddles it (half in, half out)
        self.assertNotIn("pushed out of", " ".join(d["window"][2]))

    def test_room_containment_clamps_through_wall(self) -> None:
        desk = self._obj("desk", "Desk", -2.0, 0.75, 2.5, 2.5, 0.8, 1.5,
                         yaw=90.0)  # half-depth 1.25 > 3.5-2.5
        d = self._run([desk])
        self.assertAlmostEqual(d["desk"][0][2], 2.25, places=6)
        self.assertIn("clamped into room bounds", d["desk"][2][0])

    # --- amendment 2: clearance buffer + wall-mount floor snap ------------

    def test_clearance_pads_push_out_distance(self) -> None:
        table = self._obj("table", "Table", 0, 0.4, 0, 2.0, 0.8, 1.2)
        chair = self._obj("chair", "Chair", 0.9, 0.3, 0.0, 0.6, 0.6, 0.6)
        d0 = self._run([table, chair])  # default 0.05 clearance
        self.assertAlmostEqual(d0["chair"][0][0], 1.4, places=6)
        # give the chair a 0.5 m personal-space buffer: it must end up
        # farther out than with the default
        chair2 = self._obj("chair", "Chair", 0.9, 0.3, 0.0, 0.6, 0.6, 0.6)
        chair2 = chair2.model_copy(update={"clearance": 0.5})
        d1 = self._run([table, chair2])
        self.assertAlmostEqual(d1["chair"][0][0], 1.85, places=6)
        gap = d1["chair"][0][0] - (1.0 + 0.3)  # beyond bare face contact
        self.assertAlmostEqual(gap, 0.55, places=6)  # 0.05 + 0.5 clearance

    def test_embedded_thickness_backstop_clamps_door(self) -> None:
        """Amendment 4: a wall-mounted embedded object thicker than
        EMBEDDED_THICKNESS_MAX (the 154622 door: adjacent 1.5 m block)
        is clamped in mount math, mesh sizing, and zone blockers alike;
        adjacent mounts (sconces) are untouched."""
        door = self._obj(
            "main_door", "Main Door", 0, 1.4, 5.9, 1.4, 2.8, 1.5,
            mount={"anchor": "wall_south", "relation": "embedded",
                   "offset_along": 0.0, "height": 0.0},
        )
        with self.assertLogs("godot_builder.build", level="WARNING") as logs:
            scene = _min_scene([door])
            text = build_scene_text(scene)
        self.assertTrue(
            any("embedded thickness clamp" in line for line in logs.output),
            logs.output,
        )
        # emitted mesh size: encoding-agnostic reorder puts width=max
        # (1.5) along the wall and clamped thickness (0.5) through it
        self.assertIn("Vector3(1.5, 2.8, 0.5)", text)
        # ...and the origin sits ON the wall plane (z = +6.0), straddling
        self.assertIn("0, 1.4, 6)", text)

    def test_wall_mount_axis_encoding_agnostic(self) -> None:
        """Amendment 5: the LLM writes the thin axis in either horizontal
        slot (thin-in-x for east/west walls, thin-in-z for north/south).
        The reorder must make both encodings equivalent — regression for
        the 185751 window slivers (Vector3(0.15, 2, 0.5))."""
        east_window = self._obj(
            "win_e", "East Window", 0, 1.8, 5.9, 0.15, 2.0, 1.8,
            mount={"anchor": "wall_east", "relation": "embedded",
                   "offset_along": -3.0, "height": 0.8},
        )
        north_door = self._obj(
            "door_n", "Kitchen Door", 0, 1.2, 5.9, 0.2, 2.4, 2.0,
            mount={"anchor": "wall_north", "relation": "embedded",
                   "offset_along": 0.0, "height": 0.0},
        )
        scene = _min_scene(
            [east_window, north_door], room_size=(12.0, 5.0, 12.0)
        )
        text = build_scene_text(scene)
        # east window: thin 0.15 through the wall, 1.8 wide along it
        self.assertIn("Vector3(1.8, 2, 0.15)", text)
        # north door: thin 0.2, 2.0 wide along the wall
        self.assertIn("Vector3(2, 2.4, 0.2)", text)

    def test_hanging_clamp_keeps_head_clearance(self) -> None:
        """Amendment 5: a ceiling fixture never hangs below 2.0 m — the
        185751 chandelier (2.5 m drop, 4 m ceiling) walled off head-height
        space at the room center."""
        chandelier = self._obj(
            "chand", "Main Chandelier", 0, 2.75, 0, 1.5, 2.5, 1.5,
            collision="mesh",
            mount={"anchor": "ceiling", "relation": "hanging",
                   "offset_along": 0.0, "height": 0.0},
        )
        with self.assertLogs("godot_builder.build", level="WARNING") as logs:
            text = build_scene_text(
                _min_scene([chandelier], room_size=(12.0, 4.0, 12.0))
            )
        self.assertTrue(
            any("hanging drop clamp" in line for line in logs.output),
            logs.output,
        )
        # drop clamped 2.5 -> 2.0 (max_y = ceiling - HANGING_MIN_BOTTOM);
        # center y = 4 - 0 - 1.0 = 3.0, so the bottom sits at exactly
        # 2.0 m — above head height
        self.assertIn("Vector3(1.5, 2, 1.5)", text)
        self.assertIn(", 3, 0)", text)

    def test_adjacent_mounts_escape_thickness_clamp(self) -> None:
        # Sconces/bookshelves legitimately protrude — adjacent relation
        # must never be thickness-clamped; the reorder puts the wide axis
        # along the wall (0.9) and thin along the normal (0.4).
        sconce = self._obj(
            "sconce", "Sconce", 0, 2.3, 5.8, 0.4, 1.0, 0.9,
            mount={"anchor": "wall_south", "relation": "adjacent",
                   "offset_along": 0.0, "height": 1.8},
        )
        scene = _min_scene([sconce])
        text = build_scene_text(scene)
        self.assertIn("Vector3(0.9, 1, 0.4)", text)

    def test_clamp_does_not_introduce_overlap(self) -> None:
        """Amendment 6: the containment clamp ran LAST and could drag an
        object straight into a solid (194849: chair placed at z=4.5,
        outside the shell, clamped to 2.75 into Table 1). The bounded
        second sweep must push clamp-introduced overlaps back out."""
        table = self._obj(
            "table_1", "Round Table 1", -4, 0.375, 2.2, 1.6, 0.75, 1.6,
            mount={"anchor": "floor", "relation": "on",
                   "offset_along": 0.0, "height": 0.75},
        )
        chair = self._obj(
            "chair_1b", "Chair 1B", -4, 0.45, 4.5, 0.5, 0.9, 0.5,
            mount={"anchor": "floor", "relation": "on",
                   "offset_along": 0.0, "height": 0.9},
        )
        d = self._run([table, chair], room=(12.0, 5.0, 6.0))
        cx, cy, cz = d["chair_1b"][0]
        # chair was clamped inside the shell...
        self.assertLessEqual(abs(cz) + 0.25, 3.0 + 1e-6)
        # ...but does NOT end up inside the table: XZ AABBs (with
        # clearances) must not intersect
        dx = abs(cx - d["table_1"][0][0])
        dz = abs(cz - d["table_1"][0][2])
        self.assertFalse(
            dx < 0.8 + 0.25 + 0.1 and dz < 0.8 + 0.25 + 0.1,
            f"chair clamped into the table: chair=({cx}, {cz})",
        )

    def test_ceiling_mount_contained_in_shell(self) -> None:
        """Amendment 6: ceiling-hanging solids are clamped XZ into the
        shell (194849: the chandelier hung at z=3.0, the south wall
        plane). Y stays owned by the mount math."""
        chandelier = self._obj(
            "chand", "Main Chandelier", 0, 3.75, 3.0, 0.5, 0.5, 0.5,
            mount={"anchor": "ceiling", "relation": "hanging",
                   "offset_along": 0.0, "height": 0.0},
        )
        d = self._run([chandelier], room=(12.0, 4.0, 6.0))
        x, y, z = d["chand"][0]
        self.assertAlmostEqual(y, 3.75, places=6)  # mount math untouched
        self.assertLessEqual(abs(z) + 0.25, 3.0 + 1e-6)
        self.assertAlmostEqual(z, 2.75, places=6)  # clamped inward

    def test_decor_exempt_from_wall_slots(self) -> None:
        """Amendment 6: collision-none wall decor (sconce-light objects)
        neither occupies wall slots nor gets shifted off its fixture."""
        sconce = self._obj(
            "sconce", "Sconce", -2, 2.2, 2.95, 0.3, 0.6, 0.1,
            mount={"anchor": "wall_south", "relation": "adjacent",
                   "offset_along": -2.0, "height": 1.9},
        )
        light = self._obj(
            "sconce_light", "Sconce Light", -2, 2.2, 2.95, 0.3, 0.3, 0.3,
            collision="none",
            mount={"anchor": "wall_south", "relation": "adjacent",
                   "offset_along": -2.0, "height": 1.9},
        )
        d = self._run([sconce, light], room=(12.0, 5.0, 6.0))
        # both keep the declared offset — no slot competition
        self.assertAlmostEqual(d["sconce_light"][0][0], -2.0, places=6)
        self.assertAlmostEqual(d["sconce"][0][0], -2.0, places=6)

    def test_wall_mount_near_floor_snaps_down(self) -> None:
        room = (8.5, 3.5, 7.0)
        door = self._obj("door", "Main Door", 0, 1.0, 0, 1.2, 2.1, 0.15,
                         collision="none",
                         mount={"anchor": "wall_east", "relation": "embedded",
                                "height": 0.2})  # LLM fumble
        origin, _eul, warns = _mount_transform(door, room)
        self.assertAlmostEqual(origin[1], 2.1 / 2.0, places=6)
        self.assertTrue(any("floor" in w for w in warns), warns)
        window = self._obj("window", "Window", 0, 1.0, 0, 1.5, 1.2, 0.15,
                           collision="none",
                           mount={"anchor": "wall_east", "relation": "embedded",
                                  "height": 0.9})  # real sill — untouched
        origin_w, _eul_w, warns_w = _mount_transform(window, room)
        self.assertAlmostEqual(origin_w[1], 0.9 + 1.2 / 2.0, places=6)
        self.assertEqual(warns_w, [])


    def test_door_push_survives_containment_clamp(self) -> None:
        """Amendment 4: shell-aware push axis. Regression for the live
        154622 build — a wall-mounted door pushed a table along z OUTSIDE
        the shell, and the containment clamp then shoved it straight back
        INTO the door. The push must choose the axis that stays inside."""
        door = self._obj(
            "main_door", "Main Door Frame", 0, 1.4, 5.25, 1.4, 2.8, 1.5,
            mount={"anchor": "wall_south", "relation": "adjacent",
                   "offset_along": 0.0, "height": 0.0},
        )
        table = self._obj(
            "table_3", "Round Table 3", 0, 0.4, 5.1, 1.8, 0.8, 1.8,
            mount={"anchor": "floor", "relation": "on",
                   "offset_along": 0.0, "height": 0.75},
        )
        d = self._run([door, table], room=(24.0, 5.0, 12.0))
        tx, ty, tz = d["table_3"][0]
        # Apron (amendment 4) + amendment-5 reorder: the door's thin axis
        # is 1.4 (min(1.4, 1.5)), so adjacent az = 6 - 0.7 = 5.3; pads
        # haz = 0.7+1.05, hbz = 0.95; least penetration z (2.50 < 2.75)
        # applies sep 2.70 -> tz = 5.3 - 2.70 = 2.60. The user's rule
        # holds: no furniture within 2 m of the door.
        self.assertAlmostEqual(tz, 2.60, places=6)
        self.assertGreaterEqual(abs(tz - 5.3), 2.0 - 1e-6)
        # door itself never moved (wall mounts push but never move)
        self.assertEqual(d["main_door"][0], (0.0, 1.4, 5.3))

    def test_door_push_prefers_axis_inside_shell(self) -> None:
        """Amendment 4 core case: narrow room makes the least-penetration
        (z) push candidate land OUTSIDE the shell — the resolver must
        switch to the x axis instead of push-then-clamp-undo."""
        door = self._obj(
            "main_door", "Main Door Frame", 0, 1.4, 0.75, 1.4, 2.8, 1.5,
            mount={"anchor": "wall_south", "relation": "adjacent",
                   "offset_along": 0.0, "height": 0.0},
        )
        table = self._obj(
            "table_3", "Round Table 3", 0, 0.4, 0.6, 1.8, 0.8, 1.8,
            mount={"anchor": "floor", "relation": "on",
                   "offset_along": 0.0, "height": 0.75},
        )
        d = self._run([door, table], room=(24.0, 5.0, 3.0))
        tx, ty, tz = d["table_3"][0]
        # Amendment-5 reorder: door thin axis = 1.4, adjacent az =
        # 1.5 - 0.7 = 0.8; apron pads haz = 0.7+1.05 = 1.75, hbz = 0.95
        # -> z candidate 0.8 - 2.70 = -1.9 -> |z|+0.95 = 2.85 exceeds the
        # 1.5 half-depth — infeasible. x wins (2.75): nbx = 0 + 1.80+0.95.
        self.assertAlmostEqual(tx, 2.75, places=6)
        self.assertAlmostEqual(tz, 0.6, places=6)  # 0.6+0.9 = 1.5 fits exactly
        # and the final position is inside the shell (clamp only trims z)
        self.assertLessEqual(abs(tx) + 0.9, 12.0)
        self.assertLessEqual(abs(tz) + 0.9, 1.5)
        # no 2D overlap with the door remains (apron-padded separation)
        self.assertGreaterEqual(abs(tx), 0.7 + 1.0 + 0.05 + 0.95 - 1e-6)


class TestLightEmission(unittest.TestCase):
    """Amendment 4 R-A3 follow-ups: ranges and aim for emitted lights."""

    def test_omni_and_spot_get_explicit_range(self) -> None:
        # Godot's default range is 5 m; the 154622 sconce pools were
        # invisible because their targets sat ~6 m away. The builder
        # must emit an explicit 12 m range per kind.
        lights = [
            {"id": "l_omni", "kind": "omni", "position":
             {"x": 0.0, "y": 4.0, "z": 0.0}, "energy": 3.0,
             "color": "#ffffee"},
            {"id": "l_spot", "kind": "spot", "position":
             {"x": -2.5, "y": 2.0, "z": 5.7}, "energy": 1.2,
             "color": "#ffddaa"},
        ]
        text = build_scene_text(_min_scene([_min_object()], lights=lights))
        self.assertIn("omni_range = 12", text)
        self.assertIn("spot_range = 12", text)

    def test_spot_aims_at_room_center_height(self) -> None:
        # D-3 aim: -Z forward equals the normalized direction from the
        # light to (0, size.y/2, 0) — pitch included, not just yaw.
        lights = [
            {"id": "l_spot", "kind": "spot", "position":
             {"x": -2.5, "y": 2.0, "z": 5.7}, "energy": 1.2,
             "color": "#ffddaa"},
        ]
        text = build_scene_text(_min_scene([_min_object()], lights=lights))
        # direction to (0, 2.5, 0): d = (2.5, 0.5, -5.7), |d| = 6.243
        d = (2.5, 0.5, -5.7)
        n = math.sqrt(sum(c * c for c in d))
        want = tuple(round(c / n, 6) for c in d)
        m = re.search(
            r'\[node name="l_spot"[^\]]*\]\n'
            r'transform = Transform3D\(([^)]+)\)', text)
        self.assertIsNotNone(m)
        f = [float(v) for v in m.group(1).split(",")]
        # Godot forward = -(third column) = (-f[2], -f[5], -f[8])
        fwd = tuple(round(-f[i], 6) for i in (2, 5, 8))
        for got, exp in zip(fwd, want):
            self.assertAlmostEqual(got, exp, places=5)


class TestAssociationCaps(unittest.TestCase):
    """WB-023 pass 2: associated children stay within reach of their parent.

    Pull is XZ-only onto the cap boundary, parent->child direction
    preserved; explicit ``max_distance`` beats the kind default; wall/
    ceiling-mounted children are exempt (mount math wins); runs before
    the resolver, so a cap smaller than the parent's extent still ends
    in a non-penetrating placement.
    """

    def _obj(self, oid, name, x, y, z, sx, sy, sz, *, yaw=0.0,
             collision="box", mount=None, parent_id=None,
             association=None, max_distance=None):
        payload = {
            "id": oid, "name": name, "kind": "primitive",
            "primitive": "CubeMesh",
            "position": {"x": x, "y": y, "z": z},
            "rotation_deg": {"x": 0.0, "y": yaw, "z": 0.0},
            "scale": {"x": sx, "y": sy, "z": sz},
            "collision": collision,
        }
        if mount:
            payload["mount"] = mount
        if parent_id:
            payload["parent_id"] = parent_id
        if association:
            payload["association"] = association
        if max_distance is not None:
            payload["max_distance"] = max_distance
        return SceneObject.model_validate(payload)

    def _run(self, objects, room=(8.5, 3.5, 7.0), resolve=True):
        derived = _derive_object_transforms(objects, room)
        _enforce_association_caps(objects, derived)
        if resolve:
            _resolve_overlaps(objects, derived, room)
        return derived

    def test_child_beyond_default_cap_pulled_to_boundary(self) -> None:
        table = self._obj("table", "Table", 0, 0.4, 0, 2.0, 0.8, 1.2)
        cap = ASSOCIATION_DEFAULT_CAPS["furniture_set"]
        # 3 m out on +X — well past the 1.5 m furniture_set default
        chair = self._obj("chair", "Chair", 3.0, 0.3, 0.0, 0.6, 0.6, 0.6,
                          parent_id="table", association="furniture_set")
        d = self._run([table, chair])
        cx, cz = d["chair"][0][0], d["chair"][0][2]
        self.assertAlmostEqual(math.hypot(cx, cz), cap, places=6)
        self.assertAlmostEqual(cx, cap, places=6)  # direction preserved
        self.assertAlmostEqual(cz, 0.0, places=6)
        self.assertAlmostEqual(d["chair"][0][1], 0.3, places=6)  # y untouched
        self.assertIn("cap of table", d["chair"][2][0])

    def test_explicit_max_distance_overrides_kind_default(self) -> None:
        table = self._obj("table", "Table", 0, 0.4, 0, 2.0, 0.8, 1.2)
        chair = self._obj("chair", "Chair", 1.1, 0.3, 0.0, 0.6, 0.6, 0.6,
                          parent_id="table", association="furniture_set",
                          max_distance=1.2)
        # caps-only: 1.1 m < explicit 1.2 -> cap pass leaves it alone even
        # though 1.1 < the 1.5 kind default would also allow it
        d = self._run([table, chair], resolve=False)
        self.assertEqual(d["chair"][0], (1.1, 0.3, 0.0))
        self.assertEqual([w for w in d["chair"][2] if "cap" in w], [])
        # full pipeline: chair starts inside the table footprint, so the
        # resolver still pushes it out (caps pass never authorizes overlap)
        d2 = self._run([table, chair])
        tx, tz = d2["table"][0][0], d2["table"][0][2]
        px = (1.0 + 0.3) - abs(d2["chair"][0][0] - tx)
        pz = (0.6 + 0.3) - abs(d2["chair"][0][2] - tz)
        self.assertTrue(px <= 1e-9 or pz <= 1e-9, (px, pz))

    def test_child_within_cap_untouched(self) -> None:
        table = self._obj("table", "Table", 0, 0.4, 0, 2.0, 0.8, 1.2)
        chair = self._obj("chair", "Chair", 0.0, 0.3, 1.4, 0.6, 0.6, 0.6,
                          parent_id="table", association="furniture_set")
        d = self._run([table, chair], resolve=False)
        # 1.4 m out on +Z, clear of the table's 0.6 z-half-extent: within
        # the 1.5 cap and non-overlapping, so nothing moves at all
        self.assertEqual(d["chair"][0], (0.0, 0.3, 1.4))
        self.assertEqual([w for w in d["chair"][2] if "cap" in w], [])

    def test_decor_group_default_cap(self) -> None:
        table = self._obj("parent", "Parent", 0, 0.4, 0, 1.0, 0.8, 1.0)
        decor = self._obj("decor", "Decor", 0.0, 0.3, 4.0, 0.4, 0.4, 0.4,
                          parent_id="parent", association="decor_group")
        d = self._run([table, decor])
        self.assertAlmostEqual(
            math.hypot(d["decor"][0][0], d["decor"][0][2]),
            ASSOCIATION_DEFAULT_CAPS["decor_group"], places=6,
        )

    def test_wall_mounted_child_exempt(self) -> None:
        sconce = self._obj("sconce", "Sconce", 0, 1.0, 0, 0.3, 0.3, 0.3,
                           collision="none", mount={
                               "anchor": "wall_north",
                               "relation": "adjacent",
                               "offset_along": 0.0, "height": 1.5,
                           },
                           parent_id="table", association="decor_group")
        table = self._obj("table", "Table", 3.0, 0.4, 3.0, 1.0, 0.8, 1.0)
        d = self._run([table, sconce])
        # mount math placed it adjacent-flush inside wall_north (z plane
        # at -sz/2 = -3.5; +depth/2 puts the center inside the room);
        # cap pass must not move it even though the table is ~5 m away
        ox, oy, oz = d["sconce"][0]
        self.assertAlmostEqual(oz, -7.0 / 2.0 + 0.3 / 2.0, places=6)
        self.assertAlmostEqual(ox, 0.0, places=6)
        # height is the SILL (bottom) per amendment 2: center = sill + sy/2
        self.assertAlmostEqual(oy, 1.5 + 0.3 / 2.0, places=6)
        self.assertEqual([w for w in d["sconce"][2] if "cap" in w], [])

    def test_child_centered_above_parent_is_within_cap(self) -> None:
        """dist == 0 is legal (chandelier over its table) — no nudge."""
        table = self._obj("table", "Table", 2.0, 0.4, 2.0, 1.0, 0.8, 1.0)
        lamp = self._obj("lamp", "Lamp", 2.0, 1.5, 2.0, 0.4, 0.4, 0.4,
                         collision="none",
                         parent_id="table", association="decor_group")
        d = self._run([table, lamp])
        self.assertEqual(d["lamp"][0], (2.0, 1.5, 2.0))
        self.assertEqual([w for w in d["lamp"][2] if "cap" in w], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)



class WallTangentApronPushTest(unittest.TestCase):
    """WB-034: a wall-backed hearth pushed by a floor-reaching wall mount
    (door apron) must slide ALONG the wall - staying on it - clear of the
    apron, not be pushed into the room (the 174926 run: fireplace 1.15 m
    off the S wall)."""

    def _scene(self):
        from models.schema import SceneDescription
        scene = {
            "schema_version": "1",
            "name": "Common Room",
            "description": "tavern common room",
            "rooms": [{
                "id": "common_room", "name": "Common Room",
                "size": {"x": 14.0, "y": 7.0, "z": 11.0},
                "objects": [
                    {"id": "door_01", "name": "Main Door", "kind": "primitive",
                     "primitive": "CubeMesh", "position": {"x": 0.0, "y": 0.0, "z": 5.48},
                     "rotation_deg": {"x": 0, "y": 0, "z": 0},
                     "scale": {"x": 1.2, "y": 2.2, "z": 0.2}, "collision": "box",
                     "mount": {"anchor": "wall_south", "relation": "embedded", "height": 0.0}},
                    {"id": "sconce_01", "name": "Sconce 1", "kind": "primitive",
                     "primitive": "CubeMesh", "position": {"x": -3.2, "y": 1.9, "z": 5.43},
                     "rotation_deg": {"x": 0, "y": 0, "z": 0},
                     "scale": {"x": 0.3, "y": 0.3, "z": 0.1}, "collision": "none",
                     "mount": {"anchor": "wall_south", "relation": "adjacent", "height": 1.9}},
                    {"id": "sconce_02", "name": "Sconce 2", "kind": "primitive",
                     "primitive": "CubeMesh", "position": {"x": 3.2, "y": 1.9, "z": 5.43},
                     "rotation_deg": {"x": 0, "y": 0, "z": 0},
                     "scale": {"x": 0.3, "y": 0.3, "z": 0.1}, "collision": "none",
                     "mount": {"anchor": "wall_south", "relation": "adjacent", "height": 1.9}},
                    {"id": "fireplace_01", "name": "Fireplace", "kind": "primitive",
                     "primitive": "CubeMesh", "position": {"x": 0.0, "y": 0.0, "z": 5.03},
                     "rotation_deg": {"x": 0, "y": 180, "z": 0},
                     "scale": {"x": 2.4, "y": 1.6, "z": 0.8}, "collision": "box",
                     "type": "fireplace",
                     "mount": {"anchor": "floor", "relation": "on", "height": 0.0}},
                ],
                "lights": [],
                "navmesh_hint": {"floor_y": 0.0, "walkable_area": "full_floor"},
            }],
            "player_spawn": {"position": {"x": 0.0, "y": 0.0, "z": 4.28}, "facing_deg": 0.0},
        }
        return SceneDescription.model_validate(scene)

    def test_fireplace_stays_on_the_wall(self):
        from godot_builder.build import _placement_passes
        derived, _spawn = _placement_passes(self._scene())
        fp = derived["fireplace_01"]
        # stays ON the S wall (face at 5.48, depth 0.8 -> center ~5.03)
        self.assertAlmostEqual(fp[0][2], 5.03, delta=0.3,
                               msg=f"fireplace pushed off the wall: z={fp[0][2]}")
        # clear of the door apron (door half 0.6 + apron 1.0)
        fp_lo, fp_hi = fp[0][0] - 1.25, fp[0][0] + 1.25
        self.assertFalse(fp_lo < 1.6 and -1.6 < fp_hi,
                         msg=f"fireplace still overlaps the door apron: x={fp[0][0]}")
        self.assertTrue(any("slid along" in w for w in fp[2]),
                        msg=f"expected a wall-slide warning, got {fp[2]}")
