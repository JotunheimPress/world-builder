"""WB-039 offline tests — prompt assembly (R-2.7), grid geometry (R-3.2),
the ComfyUI client against the fake server (R-7.3/R-8.7), and the map
artifact helper (R-6.1/R-8.5). No GPU, no live backend."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

os.environ.setdefault("JOTUNHEIM_USER_ROOT", tempfile.mkdtemp(prefix="wb039-test-"))

import httpx  # noqa: E402

from engine import icons, mapgen  # noqa: E402
from engine.comfy import ComfyClient, ComfyError, GraphError, build, graphs, needs  # noqa: E402
import userdata  # noqa: E402
from tests import fake_comfy_server as fake  # noqa: E402

ROOM = {
    "size": {"x": 8.0, "y": 3.0, "z": 6.0},
    "objects": [
        {"id": "window_1", "name": "a leaded window", "type": "window",
         "mount": {"anchor": "wall_north", "relation": "embedded",
                   "offset_along": 2.0, "height": 1.2},
         "position": {"x": 2.0, "y": 1.5, "z": -3.0}},
        {"id": "stove_1", "name": "a wood stove", "type": "fireplace",
         "position": {"x": 2.0, "y": 0.0, "z": 2.0}},
        {"id": "rug_1", "name": "a round rug", "type": "rug",
         "position": {"x": 0.0, "y": 0.0, "z": 0.0}},
        {"id": "tapestry_1", "name": "a tapestry", "type": "decor",
         "mount": {"anchor": "wall_east", "relation": "adjacent",
                   "offset_along": -2.5, "height": 1.8},
         "position": {"x": 4.0, "y": 1.8, "z": -2.5}},
        {"id": "chair_1", "name": "a reading chair", "type": "chair",
         "position": {"x": 1.0, "y": 0.0, "z": 0.5},
         "parent_id": "table_1", "association": "furniture_set"},
        {"id": "table_1", "name": "a side table", "type": "table",
         "position": {"x": 0.5, "y": 0.0, "z": 0.5}},
    ],
    "lights": [{"id": "l1", "kind": "omni", "position": {"x": 4, "y": 2.8, "z": 3},
                "energy": 2.0, "color": "#ffd9a0"}],
}
SCENE = {"schema_version": "1", "name": "Wizard's Study",
         "description": "a study", "rooms": [ROOM],
         "player_spawn": {"position": {"x": 1, "y": 0, "z": 1}, "facing_deg": 90}}

PROMPT = "A cozy wizard's study in a stone tower."


class AssemblyTests(unittest.TestCase):
    """R-7.1 — deterministic assembly: order, prose, conversion, omission."""

    def setUp(self):
        self.out = mapgen.build_map_prompt(PROMPT, SCENE, "  moody lantern light  ")

    def test_prompt_is_the_verbatim_seed(self):
        self.assertTrue(self.out.startswith(PROMPT))

    def test_wall_mount_names_wall_and_thirds(self):
        # north wall (len 8): offset 2.0 from center -> east of center -> east end
        self.assertIn("a leaded window on the north wall, toward the east end",
                      self.out)
        # east wall (len 6): offset -2.5 from center -> toward the north end
        self.assertIn("a tapestry on the east wall, toward the north end",
                      self.out)

    def test_floor_prose_and_association(self):
        # centered coords: stove x=+1 (east of center), z=+4 (south)
        self.assertIn("a wood stove in the southeast corner of the room", self.out)
        self.assertIn("a round rug in the middle of the room", self.out)
        self.assertIn("a reading chair beside the a side table", self.out)

    def test_light_phrase_from_typed_fixture(self):
        # the stove is typed fireplace -> cheery fire phrase (overrides window)
        self.assertIn("has a cheery fire burning on the hearth", self.out)

    def test_style_suffix_converts_meters_to_feet(self):
        self.assertIn("map of a 26 by 20 foot room", self.out)
        self.assertIn("D&D battlemap", self.out)

    def test_map_notes_come_last(self):
        self.assertTrue(self.out.endswith("moody lantern light"))

    def test_empty_notes_are_omitted(self):
        out = mapgen.build_map_prompt(PROMPT, SCENE, "")
        self.assertFalse(out.endswith("moody lantern light"))
        self.assertTrue(out.endswith("No first-person view, "
                                     "no ceiling, no horizon."))

    def test_no_lights_and_no_window_means_dim(self):
        room = json.loads(json.dumps(ROOM))
        room["objects"] = [o for o in room["objects"]
                           if o.get("type") not in ("window", "fireplace")]
        out = mapgen.build_map_prompt(PROMPT, {"rooms": [room]})
        self.assertIn("in dim lamplight", out)
    def test_strict_guard_in_suffix(self):
        """R-10.4 — the single-room guard."""
        self.assertIn("Exactly one room", self.out)
        self.assertIn("no additional rooms or buildings", self.out)

    def test_objects_flag_drops_sentences(self):
        """R-10.3 — under ControlNet the sketch carries placement."""
        out = mapgen.build_map_prompt(PROMPT, SCENE, "", objects=False)
        self.assertNotIn("The room contains", out)
        self.assertIn("Top-down view", out)
        self.assertIn("has a cheery fire burning on the hearth", out)


    def test_is_pure(self):
        self.assertEqual(mapgen.build_map_prompt(PROMPT, SCENE),
                         mapgen.build_map_prompt(PROMPT, SCENE, ""))


class GridTests(unittest.TestCase):
    """R-7.2 — overlay geometry on a synthetic PNG, deterministic."""

    def _png(self, w=100, h=60, rgb=(200, 180, 140)):
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (w, h), rgb).save(buf, "PNG")
        return buf.getvalue()

    def test_cell_counts_follow_room_feet(self):
        # 8 m x 6 m -> 26 ft x 20 ft -> 5 cells across, 4 down
        png = self._png(100, 60)
        out = mapgen.draw_grid(png, 8.0, 6.0)
        self.assertNotEqual(out, png)
        from PIL import Image

        img = Image.open(io.BytesIO(out)).convert("RGB")
        # a vertical line near x = 100*1/5 = 20 has the overlay colour
        self.assertNotEqual(img.getpixel((20, 30)), (200, 180, 140))
        self.assertEqual(img.getpixel((10, 22)), (200, 180, 140))  # between lines
        # a horizontal line near y = 60*1/4 = 15
        self.assertNotEqual(img.getpixel((50, 15)), (200, 180, 140))

    def test_deterministic_bytes(self):
        png = self._png()
        self.assertEqual(mapgen.draw_grid(png, 8.0, 6.0),
                         mapgen.draw_grid(png, 8.0, 6.0))


class SaveMapTests(unittest.TestCase):
    """R-6.1/R-8.5 — timestamped, never overwritten, provenance beside it."""

    def test_saves_png_and_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("JOTUNHEIM_USER_ROOT")
            os.environ["JOTUNHEIM_USER_ROOT"] = tmp
            try:
                p1 = userdata.save_map("proj", "Wizard's Study", b"PNG1",
                                       {"seed": 7, "prompt": "x"})
                p2 = userdata.save_map("proj", "Wizard's Study", b"PNG2")
            finally:
                if old is None:
                    os.environ.pop("JOTUNHEIM_USER_ROOT", None)
                else:
                    os.environ["JOTUNHEIM_USER_ROOT"] = old
            self.assertEqual(p1.parent.name, "map")
            self.assertNotEqual(p1.name, p2.name)      # never overwritten
            self.assertTrue(p1.read_bytes() == b"PNG1")
            prov = json.loads((p1.parent / (p1.stem + ".json")).read_text())
            self.assertEqual(prov["seed"], 7)
            self.assertFalse((p2.parent / (p2.stem + ".json")).exists())


class LabelTests(unittest.TestCase):
    """The labeled review twin — names at resolved plan positions."""

    def test_labeled_twin_is_deterministic_and_distinct(self):
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (100, 60), (200, 180, 140)).save(buf, "PNG")
        png = buf.getvalue()
        out = mapgen.label_map(png, SCENE)
        img = Image.open(io.BytesIO(out))
        self.assertEqual(img.size, (100, 60))
        self.assertNotEqual(out, png)          # labels drawn
        self.assertEqual(out, mapgen.label_map(png, SCENE))  # deterministic

    def test_edge_labels_are_clamped_inside(self):
        """An object on the room boundary keeps its label inside the frame."""
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (100, 60), (200, 180, 140)).save(buf, "PNG")
        room = json.loads(json.dumps(ROOM))
        edge = {"id": "edge_1", "name": "Edge Thing", "type": "shelf",
                "position": {"x": 8.0, "y": 0.0, "z": 6.0}}   # exact corner
        room["objects"].append(edge)
        out = mapgen.label_map(buf.getvalue(), {"rooms": [room]})
        img = Image.open(io.BytesIO(out)).convert("RGB")
        w, h = img.size
        # WB-047 #46.1: labels map through the aspect-correct room rect —
        # the corner object's clamped white chip covers the rect's corner
        # region (it no longer reaches the bare image corner, because the
        # rect is letterboxed into the square canvas)
        l0, t0, rw, rh = mapgen.room_rect(8.0, 6.0, w, h)
        bg = (200, 180, 140)
        covered = any(
            img.getpixel((px, py)) != bg
            for px in range(max(0, int(l0 + rw) - 14), min(w, int(l0 + rw)))
            for py in range(max(0, int(t0 + rh) - 14), min(h, int(t0 + rh))))
        self.assertTrue(covered,
                        "the corner object's chip must cover the rect corner")



class GraphTests(unittest.TestCase):
    """Graph builders keep npc_maker's node ids/wiring on the same input."""

    def test_sdxl_graph_shape(self):
        profile = graphs.map_profile()
        graph = build(profile, "a map", "bad", 42)
        self.assertEqual(graph["1"]["class_type"], "CheckpointLoaderSimple")
        self.assertEqual(graph["7"]["inputs"]["filename_prefix"], graphs.PREFIX)
        self.assertEqual(graph["2"]["inputs"]["text_g"], "a map")

    def test_needs_and_unknown_family(self):
        profile = graphs.map_profile()
        self.assertEqual(list(needs(profile)), ["checkpoints"])
        with self.assertRaises(GraphError):
            build({**profile, "family": "nope"}, "x", "", 1)

    def test_sd15_graph_uses_plain_text_encode(self):
        """SD1.5-class checkpoints (AbsoluteReality) refuse CLIPTextEncodeSDXL
        — the live-run finding, 2026-12-12."""
        profile = {**graphs.map_profile(), "family": "sd15"}
        graph = build(profile, "a map", "bad", 7)
        self.assertEqual(graph["2"]["class_type"], "CLIPTextEncode")
        self.assertEqual(graph["2"]["inputs"]["text"], "a map")
        self.assertEqual(graph["3"]["inputs"]["text"], "bad")
        self.assertEqual(graph["1"]["inputs"]["ckpt_name"], profile["checkpoint"])
        # CheckpointLoaderSimple outputs: 0=MODEL, 1=CLIP, 2=VAE — the live
        # refusal of 2026-12-12 was a CLIP input linked to output 0.
        self.assertEqual(graph["2"]["inputs"]["clip"], ["1", 1])
        self.assertEqual(graph["6"]["inputs"]["vae"], ["1", 2])

    def test_lora_inserts_loader_and_remaps(self):
        """WB_MAP_LORA: the LoraLoader node sits between the checkpoint's
        MODEL/CLIP outputs and their consumers; pre-flight checks the file."""
        profile = {**graphs.map_profile(),
                   "lora": "sdxl_dnd_battlemap_lora.safetensors"}
        self.assertEqual(needs(profile)["loras"],
                         "sdxl_dnd_battlemap_lora.safetensors")
        graph = build(profile, "a map", "bad", 9)
        self.assertEqual(graph["1l"]["class_type"], "LoraLoader")
        self.assertEqual(graph["1l"]["inputs"]["model"], ["1", 0])
        self.assertEqual(graph["1l"]["inputs"]["clip"], ["1", 1])
        self.assertEqual(graph["5"]["inputs"]["model"], ["1l", 0])
        self.assertEqual(graph["2"]["inputs"]["clip"], ["1l", 1])
        self.assertEqual(graph["3"]["inputs"]["clip"], ["1l", 1])
        self.assertEqual(graph["6"]["inputs"]["vae"], ["1", 2])  # VAE bypasses the LoRA


class ClientTests(unittest.TestCase):
    """R-7.3/R-8.7 — the real client code against the fake server."""

    def _client(self):
        return ComfyClient(base_url="http://fake", poll_s=0.01,
                           transport=httpx.ASGITransport(app=fake.app))

    def setUp(self):
        fake.STATE.reset()

    def test_happy_path_returns_png(self):
        import asyncio

        async def run():
            c = _fake_client()
            profile = graphs.map_profile()
            await c.check(needs(profile))
            pid = await c.queue(build(profile, "a map", "bad", 1))
            pics = await c.wait(pid)
            await c.forget(pid)
            return pics

        pics = asyncio.run(run())
        self.assertEqual(len(pics), 1)
        self.assertEqual(pics[0][:4].hex(), "89504e47")   # PNG magic

    def test_pre_flight_missing_file(self):
        import asyncio

        from engine.comfy import NotInstalled

        async def run():
            c = _fake_client()
            await c.check({"checkpoints": "not_there.safetensors"})

        with self.assertRaises(NotInstalled):
            asyncio.run(run())

    def test_refusal_and_failure_surface_reason(self):
        import asyncio

        async def run():
            c = _fake_client()
            fake.STATE.refuse = "nope"
            try:
                await c.queue({"1": {}})
            finally:
                fake.STATE.refuse = ""
            fake.STATE.fail = "OOM in the sampler"
            pid = await c.queue(build(graphs.map_profile(), "x", "", 2))
            await c.wait(pid)

        with self.assertRaises(ComfyError):
            asyncio.run(run())

    def test_hold_then_interrupt_is_cancelled(self):
        import asyncio

        async def run():
            c = _fake_client()
            fake.STATE.hold = True
            pid = await c.queue(build(graphs.map_profile(), "x", "", 3))
            try:
                await asyncio.wait_for(c.wait(pid), 0.5)
            except (asyncio.TimeoutError, TimeoutError):
                pass
            await c.interrupt(pid)
            await c.wait(pid)          # now answers execution_interrupted

        with self.assertRaises(ComfyError):  # ComfyCancelled is a ComfyError
            asyncio.run(run())

    def test_lost_job_detection(self):
        import asyncio

        async def run():
            c = _fake_client()
            pid = await c.queue(build(graphs.map_profile(), "x", "", 4))
            fake.STATE.jobs[pid]["lost"] = True
            await c.wait(pid)

        with self.assertRaises(ComfyError) as ctx:
            asyncio.run(run())
        self.assertIn("lost the drawing", str(ctx.exception))

    def test_unreachable_is_typed(self):
        import asyncio

        from engine.comfy import ComfyUnreachable

        async def run():
            c = ComfyClient(base_url="http://127.0.0.1:1", timeout=0.2)
            await c.installed("checkpoints")

        with self.assertRaises(ComfyUnreachable):
            asyncio.run(run())


class SketchTests(unittest.TestCase):
    """R-10.5 — the grid-free control sketch + sketch-frame label mapping."""

    def test_sketch_is_deterministic_and_shaped(self):
        from PIL import Image

        import io

        a = mapgen.render_control_sketch(SCENE)
        b = mapgen.render_control_sketch(SCENE)
        self.assertEqual(a, b)
        img = Image.open(io.BytesIO(a))
        self.assertEqual(img.size, (1024, 1024))

    def test_sketch_geometry_margins(self):
        l, t, rw, rh = mapgen.sketch_geometry(SCENE, 1024)
        margin = 1024 * mapgen.SKETCH_MARGIN
        self.assertGreaterEqual(l, margin - 1)
        self.assertGreaterEqual(t, margin - 1)
        self.assertLessEqual(l + rw, 1024 - margin + 1)
        # aspect-preserving: rw/rh == size_x/size_z (the fixture is 8x6 m)
        self.assertAlmostEqual(rw / rh, 8.0 / 6.0, places=6)

    def test_labels_in_sketch_frame_land_in_the_room(self):
        from PIL import Image

        import io

        png = mapgen.render_control_sketch(SCENE)
        out = mapgen.label_map(png, SCENE, frame="sketch")
        img = Image.open(io.BytesIO(out))
        self.assertEqual(img.size, (1024, 1024))

    def test_numbers_style_adds_a_legend_panel(self):
        from PIL import Image

        import io

        png = mapgen.render_control_sketch(SCENE)
        out = mapgen.label_map(png, SCENE, frame="sketch", style="numbers")
        img = Image.open(io.BytesIO(out))
        self.assertEqual(img.size, (1024 + 280, 1024))
        self.assertEqual(out, mapgen.label_map(png, SCENE, frame="sketch",
                                               style="numbers"))
        # the legend text lives INSIDE the panel, not over the map
        img = img.convert("RGBA")
        panel_dark = sum(1 for x in range(1024 + 40, img.width)
                         for y in range(0, 200)
                         if sum(img.getpixel((x, y))[:3]) < 250)
        self.assertGreater(panel_dark, 50)
        over_map = sum(1 for x in range(240, 300)
                       for y in range(0, 60)
                       if sum(img.getpixel((x, y))[:3]) < 250)
        self.assertEqual(over_map, 0)   # nothing drawn over the art there


class NormalizeTests(unittest.TestCase):
    """WB-044 — flood-fill background removal keeps interior pixels."""

    def test_interior_matching_pixels_survive(self):
        from PIL import Image

        import io

        # green border, object = red square with a green center dot:
        # a color-distance wipe would hole the dot; flood fill keeps it
        img = Image.new("RGBA", (32, 32), (0, 200, 0, 255))
        px = img.load()
        for x in range(8, 24):
            for y in range(8, 24):
                px[x, y] = (200, 40, 40, 255)
        for x in range(14, 18):
            for y in range(14, 18):
                px[x, y] = (0, 200, 0, 255)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        out = icons.normalize_icon(buf.getvalue())
        got = Image.open(io.BytesIO(out)).convert("RGBA")
        greens = sum(1 for p in got.getdata()
                     if p[3] and abs(p[0] - 0) < 60 and abs(p[1] - 200) < 60)
        self.assertGreater(greens, 0)     # the interior dot survived

    def test_white_background_also_removed(self):
        from PIL import Image

        import io

        img = Image.new("RGBA", (32, 32), (255, 255, 255, 255))
        px = img.load()
        for x in range(8, 24):
            for y in range(8, 24):
                px[x, y] = (180, 60, 40, 255)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        out = icons.normalize_icon(buf.getvalue())
        got = Image.open(io.BytesIO(out)).convert("RGBA")
        # trim: the background is gone — the crop is exactly the object bbox
        self.assertEqual(got.size, (16, 16))
        self.assertTrue(all(p[3] == 255 for p in got.getdata()))


class AssembleTests(unittest.TestCase):
    """WB-044 D-4 — composed battlemap: deterministic assembly."""

    ICON = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000100000001008060000"
        "1ff3ff610000001b49444154789c63fcffff3f0304ff0134c2fc"
        "ccf017d0040ff9e90000000049454e44ae426082")

    def _icon(self):
        from PIL import Image

        import io

        buf = io.BytesIO()
        Image.new("RGBA", (16, 16), (180, 60, 40, 255)).save(buf, "PNG")
        return buf.getvalue()

    def test_assembly_is_deterministic_and_uses_icons(self):
        import io

        from PIL import Image

        icons = {"table": self._icon()}
        a = mapgen.assemble_battlemap(SCENE, icons)
        self.assertEqual(a, mapgen.assemble_battlemap(SCENE, icons))
        img = Image.open(io.BytesIO(a))
        self.assertEqual(img.size, (1024, 1024))
        # an icon pasted changes the output vs the no-icon (placeholder) run
        self.assertNotEqual(a, mapgen.assemble_battlemap(SCENE, {}))

    def test_door_window_never_paste_icons(self):
        """Door/window are wall features by TYPE — their library icons
        (opaque backgrounds) must never reach the canvas."""
        room = json.loads(json.dumps(ROOM))
        room["objects"] = [{"id": "door_1", "name": "a door", "type": "door",
                            "position": {"x": 0.0, "y": 0.0, "z": -3.0},
                            "rotation_deg": {"x": 0, "y": 0, "z": 0},
                            "scale": {"x": 1, "y": 1, "z": 1},
                            "collision": "box"}]
        scene = {"rooms": [room]}
        a = mapgen.assemble_battlemap(scene, {"door": self._icon()})
        self.assertEqual(a, mapgen.assemble_battlemap(scene, {}))

    def test_small_objects_get_a_visible_footprint(self):
        """Owner live check: scale-0.05 objects vanished — the 0.5 m floor
        keeps every icon at least about one grid square."""
        import io

        from PIL import Image

        room = json.loads(json.dumps(ROOM))
        room["objects"] = [{"id": "pin_1", "name": "a pin", "type": "table",
                            "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                            "rotation_deg": {"x": 0, "y": 0, "z": 0},
                            "scale": {"x": 0.05, "y": 0.05, "z": 0.05},
                            "collision": "box"}]
        buf = io.BytesIO()
        Image.new("RGBA", (16, 16), (180, 60, 40, 255)).save(buf, "PNG")
        out = mapgen.assemble_battlemap({"rooms": [room]}, {"table": buf.getvalue()})
        img = Image.open(io.BytesIO(out)).convert("RGB")
        # the room center — the pin's position — shows the icon, not floor
        l, t2, rw, rh = mapgen.sketch_geometry({"rooms": [room]}, 1024)
        cx, cy = round(l + 0.5 * rw), round(t2 + 0.5 * rh)
        r, g, b = img.getpixel((cx, cy))
        self.assertTrue(r > 140 and g < 110 and b < 90,
                        f"expected the red icon at the center, got {(r, g, b)}")

    def test_floor_tile_changes_the_floor(self):
        from PIL import Image

        import io

        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (120, 90, 60)).save(buf, "PNG")
        with_tile = mapgen.assemble_battlemap(SCENE, {}, floor_tile=buf.getvalue())
        without = mapgen.assemble_battlemap(SCENE, {})
        self.assertNotEqual(with_tile, without)


class BuildRowTests(unittest.TestCase):
    """R-9.1 — the Confirm row renders Map + 3D Scene + Map notes, wired."""

    def test_row_elements_and_wiring(self):
        src = (Path(REPO_ROOT) / "appcode" / "wb.py").read_text(encoding="utf-8")
        for needle in ("id='wb-build-map'", "id='wb-build'",
                       "id='wb-map-notes'", "id='wb-confirm-battlemap'"):
            self.assertIn(needle, src)
        self.assertIn("self._generate_map()", src)
        self.assertIn("Map().generate(", src)


def _fake_client():
    return ComfyClient(base_url="http://fake", poll_s=0.01,
                       transport=httpx.ASGITransport(app=fake.app))


class ControlTests(unittest.TestCase):
    """R-10 — the ControlNet variant (layout from the drawio plan PNG)."""

    def test_control_graph_shape(self):
        profile = {**graphs.map_profile(),
                   "controlnet": "control-canny-sdxl-fp16.safetensors"}
        self.assertEqual(needs(profile)["controlnet"],
                         "control-canny-sdxl-fp16.safetensors")
        graph = graphs.build_control(profile, "a map", "bad", 11, "ctrl.png")
        self.assertEqual(graph["9"]["class_type"], "LoadImage")
        self.assertEqual(graph["9"]["inputs"]["image"], "ctrl.png")
        self.assertEqual(graph["9c"]["inputs"]["control_net_name"],
                         profile["controlnet"])
        self.assertEqual(graph["ca"]["class_type"], "ControlNetApplyAdvanced")
        self.assertEqual(graph["ca"]["inputs"]["strength"],
                         profile["control_strength"])
        self.assertEqual(graph["5"]["inputs"]["positive"], ["ca", 0])
        self.assertEqual(graph["5"]["inputs"]["negative"], ["ca", 1])

    def test_build_control_requires_controlnet(self):
        with self.assertRaises(GraphError):
            graphs.build_control(graphs.map_profile(), "x", "", 1, "c.png")

    def test_img2img_keeps_sampler_wired(self):
        profile = graphs.map_profile()
        graph = graphs.build_img2img(profile, "a map", "bad", 13, "p.png", 0.45)
        self.assertEqual(graph["9e"]["class_type"], "VAEEncode")
        self.assertEqual(graph["9e"]["inputs"]["vae"], ["1", 2])
        self.assertEqual(graph["5"]["inputs"]["latent_image"], ["9e", 0])
        self.assertEqual(graph["5"]["inputs"]["denoise"], 0.45)

    def test_control_upload_and_queue(self):
        import asyncio

        async def run():
            c = _fake_client()
            profile = {**graphs.map_profile(),
                       "controlnet": "control-canny-sdxl-fp16.safetensors"}
            installed = await c.check(graphs.needs(profile))
            ref = await c.upload_image(b"fake-png-bytes", "ctrl-test.png")
            self.assertEqual(ref, "ctrl-test.png")
            self.assertEqual(fake.STATE.uploads["ctrl-test.png"], 14)
            pid = await c.queue(graphs.build_control(
                profile, "a map", "bad", 12, ref, installed))
            pics = await c.wait(pid)
            return len(pics)

        self.assertEqual(asyncio.run(run()), 1)




class Fix46GridTests(unittest.TestCase):
    """WB-047 #46 — grid/geometry alignment and the label nudge."""

    def _png(self, w=1024, h=1024, color=(240, 240, 240)):
        import io as _io
        from PIL import Image as _Image
        buf = _io.BytesIO()
        _Image.new("RGB", (w, h), color).save(buf, "PNG")
        return buf.getvalue()

    def test_frame_grid_cells_are_square_for_a_nonsquare_room(self):
        """#46.1: a 12x9 m room on a square image kept full-frame mapping,
        giving 128x171 px '5-ft' cells. The grid now covers the aspect-
        correct centered rect, so cells stay square."""
        out = mapgen.draw_grid(self._png(), 12.0, 9.0)
        from PIL import Image
        img = Image.open(io.BytesIO(out)).convert("RGB")
        w, h = img.size
        l0, t0, rw, rh = mapgen.room_rect(12.0, 9.0, w, h)
        # cells: cols x rows over the rect — square because the rect is
        # aspect-correct (uniform px-per-meter)
        cols, rows = mapgen._grid_cells(12.0, 9.0)
        cell = rw / cols
        self.assertAlmostEqual(rh / rows, cell, delta=1.0)
        # no grid lines in the letterbox bands (column through the rect)
        col_x = int(l0 + rw * 0.5)
        dark_ys = [y for y in range(h)
                   if sum(img.getpixel((col_x, y))) < 500]
        self.assertTrue(all(t0 <= y <= t0 + rh for y in dark_ys), dark_ys)

    def test_sketch_grid_follows_the_sketch_rect(self):
        """#46.1: in the sketch/control path the art shows the room inside
        the sketch geometry — the grid used to spread over the whole image
        and ran into the margins; it now matches sketch_geometry, like the
        labels already did."""
        scene = {"rooms": [json.loads(json.dumps(ROOM))]}
        out = mapgen.draw_grid(self._png(), 8.0, 6.0,
                               frame="sketch", scene=scene)
        from PIL import Image
        img = Image.open(io.BytesIO(out)).convert("RGB")
        w, h = img.size
        l0, t0, rw, rh = mapgen.sketch_geometry(scene, w)
        col_x = int(l0 + rw * 0.5)
        dark_ys = [y for y in range(h)
                   if sum(img.getpixel((col_x, y))) < 500]
        self.assertTrue(all(t0 <= y <= t0 + rh for y in dark_ys), dark_ys)

    def test_bottom_edge_label_stays_inside(self):
        """#46.4: the collision nudge pushed a bottom-edge chip 20 px at a
        time and never re-clamped — the chip slid past h-2."""
        from PIL import Image
        img_in = self._png(300, 200, (10, 10, 10))
        room = json.loads(json.dumps(ROOM))
        room["objects"].append(
            {"id": "south_1", "name": "Southmost Thing", "type": "shelf",
             "position": {"x": 0.0, "y": 0.0, "z": 3.0}})   # exact south wall
        out = mapgen.label_map(img_in, {"rooms": [room]})
        img = Image.open(io.BytesIO(out)).convert("RGB")
        w, h = img.size
        # the chip fill is white at alpha 0.78 over (10,10,10): any chip
        # pixel is much brighter than the background
        bright = lambda p: p[0] > 180 and p[1] > 180 and p[2] > 180
        for x in range(w):
            self.assertFalse(bright(img.getpixel((x, h - 1))),
                             f"chip pixel past the frame edge ({x},{h - 1})")

    def test_bottom_clamped_chip_tries_upward(self):
        """#46.4: a chip already clamped to the bottom skipped the nudge
        loop entirely and was drawn over the previous chip at the same
        spot; it now walks upward into free space."""
        from PIL import Image
        img_in = self._png(400, 300, (10, 10, 10))
        room = json.loads(json.dumps(ROOM))
        for oid in ("south_a", "south_b"):
            room["objects"].append(
                {"id": oid, "name": "Stacked Thing", "type": "shelf",
                 "position": {"x": 0.0, "y": 0.0, "z": 3.0}})
        out = mapgen.label_map(img_in, {"rooms": [room]})
        img = Image.open(io.BytesIO(out)).convert("RGB")
        w, h = img.size
        bright = lambda p: p[0] > 180 and p[1] > 180 and p[2] > 180
        rows_with_chip = [y for y in range(h)
                          if any(bright(img.getpixel((x, y)))
                                 for x in range(w))]
        span = max(rows_with_chip) - min(rows_with_chip)
        # two stacked chips: the second sits ABOVE the first — the white
        # band is taller than one chip alone (the old code drew both on
        # the same spot: one chip-height band pinned to the bottom)
        self.assertGreater(span, 30, rows_with_chip[:3])
        self.assertLessEqual(max(rows_with_chip), h - 2)

    def test_control_png_skips_the_plan_snapshot(self):
        """#46.7: "newest drawio png" picked the auto-saved plan-sketch.png
        (margined, labeled with the wrong frame) as the ControlNet control
        image; the picker now skips it."""
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                               / "appcode"))
        import bff.map as bff_map
        import os as _os
        import userdata as _ud
        old = _os.environ.get("JOTUNHEIM_USER_ROOT")
        try:
            tmp = tempfile.mkdtemp()
            _os.environ["JOTUNHEIM_USER_ROOT"] = tmp
            d = _ud.project_path("pick-proj") / "drawio"
            d.mkdir(parents=True)
            (d / "plan-sketch.png").write_bytes(b"NEWEST")
            (d / "tavern-map.png").write_bytes(b"OLDER")
            got = bff_map._newest_drawio_png("pick-proj")
            self.assertIsNotNone(got)
            self.assertEqual(got.name, "tavern-map.png")
        finally:
            if old is None:
                _os.environ.pop("JOTUNHEIM_USER_ROOT", None)
            else:
                _os.environ["JOTUNHEIM_USER_ROOT"] = old


if __name__ == "__main__":
    unittest.main()