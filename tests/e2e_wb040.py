#!/usr/bin/env python3
"""WB-040 live e2e — one real guided interview against a running KoboldCPP.

    .venv/bin/python tests/e2e_wb040.py ["A wizard's study"] [base_url]

Not part of the unit suite (it needs the backend); mirrors
tests/e2e_wb008.py. The state goes to a throwaway user root (a temp
JOTUNHEIM_USER_ROOT), so the real user data is never touched. Scripted
ANSWERS keep the run deterministic on OUR side — the model still does the
asking (ask), the recording (record), and the reading (digest), which is
exactly what is under test:

    ask grammar -> question + 2-3 suggestions
    record grammar -> validated values + provenance
    digest -> source fills, nothing invented
    compile -> prompt + intent draft + dry-run warnings
    save -> definition file snapshot
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from engine import creator  # noqa: E402
from engine.llm import DEFAULT_BASE_URL  # noqa: E402

TITLE = sys.argv[1] if len(sys.argv) > 1 else "A wizard's study"
BASE_URL = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_BASE_URL

ANSWERS = {
    "purpose": ("A wizard's private study where spells are prepared and "
                "old lore is read at a heavy desk"),
    "size": "about six by five meters, cramped and square",
    "mood": "hushed and dusty, faintly magical",
    "light": "one tall window with grey afternoon light and a green "
             "crystal lamp on the desk",
    "objects": ["a huge oak desk", "a tall bookshelf crammed with tomes",
                "a crystal orb on a brass stand", "two worn chairs"],
}
SOURCE_TEXT = (
    "The study door is a heavy iron-banded thing that always sticks; it "
    "opens onto the tower stair. A narrow servants' stair hides behind a "
    "bookshelf panel. The old wizard's apprentice sleeps here on a pallet "
    "in the corner when she is not fetching books for him."
)
DEEPER_ANSWER = "the iron-banded main door to the tower stair"


def _t0() -> float:
    return time.monotonic()


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="wb040-e2e-")
    os.environ["JOTUNHEIM_USER_ROOT"] = tmp
    print(f"e2e user root: {tmp}")
    print(f"backend: {BASE_URL}")

    state = creator.new_interview(title=TITLE)
    print(f"\n== interview {state.id} — {state.title!r}")

    for aspect in creator.SCENE_KIND:
        if not aspect.required or aspect.key not in ANSWERS:
            continue
        t = _t0()
        turn = creator.ask(state, base_url=BASE_URL)
        dt = round(time.monotonic() - t, 1)
        print(f"\n[ask {aspect.key} +{dt}s] {turn.text}")
        for opt in turn.options:
            print(f"   - {opt}")
        assert 2 <= len(turn.options) <= 3, "options out of range"

        answer = ANSWERS[aspect.key]
        if isinstance(answer, list):
            answer = ", ".join(answer)      # the user types free text
        t = _t0()
        creator.answer(state, answer, base_url=BASE_URL)
        dt = round(time.monotonic() - t, 1)
        st = state.aspects[aspect.key]
        print(f"[record {aspect.key} +{dt}s] {st.status}: {st.value}")
        assert st.status == "yours"

    print("\n== source digest (READ_THEN_ASK: fills only, never invents)")
    t = _t0()
    src = creator.digest_source(state, "module notes", SOURCE_TEXT,
                                base_url=BASE_URL)
    dt = round(time.monotonic() - t, 1)
    for key, st in state.aspects.items():
        if st.status == "source":
            print(f"[digest +{dt}s] {key} ({st.status}): {st.value}")
    assert state.aspects["exits"].status == "source", \
        "the digest should have settled exits"

    print("\n== go deeper: one optional aspect, asked by the model")
    creator.go_deeper(state)
    if creator.next_aspect(state) is None:
        # the digest may have settled every optional — the never-idle rule
        # then correctly reports there is nothing left to ask
        print("   (the digest already settled every optional aspect)")
    else:
        t = _t0()
        turn = creator.ask(state, base_url=BASE_URL)
        dt = round(time.monotonic() - t, 1)
        print(f"[ask {turn.aspect} +{dt}s] {turn.text}")
        for opt in turn.options:
            print(f"   - {opt}")
        t = _t0()
        creator.answer(state, DEEPER_ANSWER, base_url=BASE_URL)
        dt = round(time.monotonic() - t, 1)
        st = state.aspects[turn.aspect]
        print(f"[record {turn.aspect} +{dt}s] {st.status}: {st.value}")

    print("\n== review")
    prompt = creator.compile_prompt(state)
    intent = creator.compile_intent(state)
    warnings = creator.dry_run(state)
    print("compiled prompt:\n  " + prompt)
    print(f"draft intent: {json.dumps(intent.model_dump(), indent=2)[:400]}")
    print("dry-run warnings:")
    for w in warnings or ["  (none)"]:
        print("  " + w)

    print("\n== save")
    path = creator.save_definition("wb040-e2e", state, prompt, intent)
    print(f"definition file: {path}")
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["prompt"] == prompt
    statuses = {k: v["status"] for k, v in doc["aspects"].items()}
    print("provenance snapshot:", statuses)
    assert statuses["purpose"] == "yours"
    assert statuses["exits"] == "source"

    print(f"\nE2E OK — {len(state.calls)} model calls, "
          f"{len(state.turns)} turns, {len(state.sources)} source(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
