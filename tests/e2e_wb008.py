#!/usr/bin/env python3
"""WB-008 acceptance: single-prompt e2e against the live KoboldCPP backend.

Exercises the full pipeline: prompt_builder -> grammar-bound generate
-> strip_reasoning -> parse -> schema-validate (1 repair round).
Usage: python3 tests/e2e_wb008.py [prompt]
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.grammar import get_grammar
from services.scene_pipeline import SceneGenError, generate_scene

PROMPT = sys.argv[1] if len(sys.argv) > 1 else (
    "A good-sized common room in a fantasy-style tavern. There are a number "
    "of round, wooden tables spaced around the room each with 2-3 simple "
    "wooden chairs at them. About in the middle of the room, along one of "
    "the longer walls, is a large, stone fireplace with a roaring fire in "
    "it. There are a handful of glass windows around the room looking out "
    "into a lightly forested area. There is also a main door on the opposite "
    "wall from the stone fireplace and a single door at one end of the room "
    "leading to the kitchen."
)

def main() -> int:
    g = get_grammar()
    print(f"grammar: {len(g)} chars, {g.count(chr(10)) + 1} lines", flush=True)
    t0 = time.monotonic()
    try:
        scene = generate_scene(PROMPT)
    except SceneGenError as exc:
        print(f"FAIL after {time.monotonic() - t0:.1f}s: {exc}", flush=True)
        return 1
    dt = time.monotonic() - t0
    if hasattr(scene, "scene"):  # SceneResult -> unwrap to the Scene model
        scene = scene.scene
    out = Path(__file__).parent / "wb008_scene_out.json"
    out.write_text(scene.model_dump_json(indent=2))
    n_obj = len(scene.rooms[0].objects)
    n_light = len(scene.rooms[0].lights)
    kinds = {}
    for o in scene.rooms[0].objects:
        kinds[o.kind] = kinds.get(o.kind, 0) + 1
    print(f"PASS in {dt:.1f}s -> {out}", flush=True)
    print(f"scene: {scene.name!r} | objects={n_obj} {kinds} | lights={n_light}", flush=True)
    print(f"room size: {scene.rooms[0].size.model_dump()}", flush=True)
    print(f"spawn: {scene.player_spawn.model_dump()}", flush=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())

def _scene_payload(obj):
    """Return scene dict/json from either a SceneResult wrapper or a raw model."""
    inner = getattr(obj, 'scene', None)
    if inner is not None:
        obj = inner
    if hasattr(obj, 'model_dump_json'):
        return obj.model_dump_json()
    return obj
