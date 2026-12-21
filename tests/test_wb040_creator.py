"""WB-040 offline tests — the interview engine without a backend (spec §3).

Fake ``engine.creator.complete`` (the test_intent_solver pattern): canned
replies from a queue; every assertion runs against the pure state machine,
the prompts, and the provenance rules. No KoboldCPP, no catalog load.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from engine import creator  # noqa: E402
from engine.llm import Generation  # noqa: E402
from models.interview import (  # noqa: E402
    AspectState,
    Interview,
    InterviewSource,
)
from models.intent import IntentItem, IntentOutput  # noqa: E402

REQUIRED_KEYS = ["purpose", "size", "mood", "light", "objects"]
OPTIONAL_KEYS = ["occupants", "exits", "materials"]


def _gen(text: str, stage: str = "", attempt: int = 0) -> Generation:
    return Generation(text=text, prompt="p", params={}, latency_ms=1,
                      stage=stage, attempt=attempt, seed=1)


class FakeLLM:
    """Replaces engine.creator.complete. Replies queue in order; an queued
    Exception is raised instead (backend-failure cases)."""

    def __init__(self) -> None:
        self.queue: list = []
        self.prompts: list[str] = []

    def push(self, item) -> None:
        self.queue.append(item)

    def __call__(self, prompt, base_url="http://x:5001", **kw):
        self.prompts.append(prompt)
        if not self.queue:
            raise AssertionError("fake LLM ran dry")
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return _gen(item, stage=kw.get("stage", ""),
                    attempt=kw.get("attempt", 0))


def q(text: str, options: list[str]) -> str:
    return json.dumps({"question": text, "options": options})


def r(**members) -> str:
    return json.dumps({"set": members})


QUESTION = q("What happens here?", ["A feast hall", "A guard post"])


class KindPinningTests(unittest.TestCase):
    """R-1.4: the aspect list is pinned — order, required, shapes, caps."""

    def test_order_and_required(self) -> None:
        self.assertEqual([a.key for a in creator.SCENE_KIND],
                         REQUIRED_KEYS + OPTIONAL_KEYS)
        self.assertEqual([a.key for a in creator.SCENE_KIND if a.required],
                         REQUIRED_KEYS)

    def test_shapes(self) -> None:
        shapes = {a.key: a.shape for a in creator.SCENE_KIND}
        self.assertEqual({k for k, s in shapes.items() if s == "list"},
                         {"objects", "occupants", "exits"})

    def test_caps(self) -> None:
        for a in creator.SCENE_KIND:
            self.assertEqual(a.max_chars, 600)
            self.assertEqual(a.max_items, 8)


class ModelTests(unittest.TestCase):
    """R-2.2/R-2.3: closed vocabularies; the state round-trips."""

    def test_aspect_status_vocabulary_closed(self) -> None:
        with self.assertRaises(ValueError):
            AspectState(status="decided")

    def test_interview_status_vocabulary_closed(self) -> None:
        with self.assertRaises(ValueError):
            Interview(status="generated")   # npc_maker's word — not ours

    def test_round_trip(self) -> None:
        state = creator.new_interview(title="Feast hall")
        state.aspects["purpose"].status = "yours"
        state.aspects["purpose"].value = "a feast hall"
        state.working = "Asking about the size..."
        clone = Interview.model_validate_json(state.model_dump_json())
        self.assertEqual(clone.aspects["purpose"].status, "yours")
        self.assertEqual(clone.aspects["purpose"].value, "a feast hall")
        self.assertEqual(clone.working, "Asking about the size...")


class EngineTestCase(unittest.TestCase):
    """Base: swap creator.complete for the fake, restore on teardown."""

    def setUp(self) -> None:
        self.llm = FakeLLM()
        self._orig = creator.complete
        creator.complete = self.llm
        self.state = creator.new_interview(title="Feast hall")

    def tearDown(self) -> None:
        creator.complete = self._orig

    def settle_required(self) -> None:
        """ask + answer all five required aspects with canned replies."""
        values = {
            "purpose": "a feast hall",
            "size": "about 12 by 8 meters",
            "mood": "warm and loud",
            "light": "hearths and candles, evening",
        }
        for key in REQUIRED_KEYS:
            self.llm.push(q(f"What about the {key}?", ["suggestion one",
                                                       "suggestion two"]))
            creator.ask(self.state)
            if key in values:
                self.llm.push(r(**{key: values[key]}))
            else:
                self.llm.push(r(objects=["two long tables", "a hearth"]))
            creator.answer(self.state, "player text for " + key)


class LoopTests(EngineTestCase):
    """R-3.3/R-3.5/R-3.8: ask, answer, provenance, crash recovery."""

    def test_ask_appends_turn_and_sets_current(self) -> None:
        self.llm.push(QUESTION)
        turn = creator.ask(self.state)
        self.assertEqual(turn.role, "ai")
        self.assertEqual(turn.aspect, "purpose")
        self.assertEqual(len(turn.options), 2)
        self.assertEqual(self.state.current, "purpose")
        self.assertEqual(self.state.working, "")
        self.assertEqual(len(self.state.calls), 1)
        self.assertEqual(self.state.calls[0]["stage"], "ask")

    def test_ask_requires_2_3_options(self) -> None:
        self.llm.push(q("What happens here?", ["only one"]))  # attempt 0
        self.llm.push(q("What happens here?", ["only one"]))  # attempt 1
        with self.assertRaises(creator.CreatorError):
            creator.ask(self.state)
        self.assertEqual(self.state.turns, [])
        self.assertEqual(self.state.working, "")
        self.assertNotEqual(self.state.aspects["purpose"].status, "yours")

    def test_ask_retries_once_after_a_bad_reply(self) -> None:
        self.llm.push("not json at all")            # attempt 0
        self.llm.push(QUESTION)                     # attempt 1 succeeds
        turn = creator.ask(self.state)
        self.assertEqual(turn.aspect, "purpose")
        self.assertEqual(len(self.state.calls), 2)  # both on success
        self.assertEqual(len(self.state.turns), 1)

    def test_ask_two_failures_raise_and_stay_clean(self) -> None:
        self.llm.push("garbage one")
        self.llm.push("garbage two")
        with self.assertRaises(creator.CreatorError):
            creator.ask(self.state)
        self.assertEqual(self.state.working, "")
        self.assertEqual(self.state.turns, [])
        self.assertEqual(self.state.calls, [])

    def test_answer_sets_yours_and_advances(self) -> None:
        self.llm.push(QUESTION)
        creator.ask(self.state)
        self.llm.push(r(purpose="a feast hall"))
        creator.answer(self.state, "a feast hall for the winter court")
        st = self.state.aspects["purpose"]
        self.assertEqual(st.status, "yours")
        self.assertEqual(st.value, "a feast hall")
        self.assertEqual(self.state.current, "size")

    def test_side_fields_not_settled_by_record(self) -> None:
        """R-3.4b (live e2e lesson): the record call settles ONLY the asked
        aspect — invented side values are dropped."""
        self.llm.push(QUESTION)
        creator.ask(self.state)
        self.llm.push(r(purpose="a feast hall", mood="invented mood",
                        objects=["invented object"]))
        creator.answer(self.state, "a feast hall")
        self.assertEqual(self.state.aspects["purpose"].status, "yours")
        self.assertEqual(self.state.aspects["mood"].status, "open")
        self.assertEqual(self.state.aspects["objects"].status, "open")
        self.assertEqual(self.state.current, "size")

    def test_answer_retry_then_error_leaves_state_unchanged(self) -> None:
        self.llm.push(QUESTION)
        creator.ask(self.state)
        before = self.state.model_dump_json()
        self.llm.push("not json at all")
        self.llm.push(r(objects=["a chair"]))       # missing the asked key
        with self.assertRaises(creator.CreatorError):
            creator.answer(self.state, "whatever")
        self.assertEqual(self.state.model_dump_json(), before)
        self.assertEqual(self.state.working, "")

    def test_invalid_side_field_dropped_asked_kept(self) -> None:
        """R-3.4a (live e2e lesson): the model overreaching on a side guess
        must not kill the user's answer."""
        self.llm.push(QUESTION)
        creator.ask(self.state)
        self.llm.push(r(purpose="a feast hall", light=""))
        creator.answer(self.state, "a feast hall")
        self.assertEqual(self.state.aspects["purpose"].status, "yours")
        self.assertEqual(self.state.aspects["light"].status, "open")
        self.assertEqual(self.state.current, "size")

    def test_invalid_asked_value_still_fails(self) -> None:
        self.llm.push(QUESTION)
        creator.ask(self.state)
        self.llm.push(r(purpose=""))       # attempt 0
        self.llm.push(r(purpose=""))       # attempt 1 -> CreatorError
        with self.assertRaises(creator.CreatorError):
            creator.answer(self.state, "something")
        self.assertEqual(self.state.aspects["purpose"].status, "open")

    def test_skip_marks_skipped(self) -> None:
        self.llm.push(QUESTION)
        creator.ask(self.state)
        creator.skip(self.state)
        self.assertEqual(self.state.aspects["purpose"].status, "skipped")
        self.assertEqual(self.state.current, "size")

    def test_decide_marks_ai(self) -> None:
        self.llm.push(QUESTION)
        creator.ask(self.state)
        self.llm.push(r(purpose="a mercenary company's muster yard"))
        creator.decide(self.state)
        st = self.state.aspects["purpose"]
        self.assertEqual(st.status, "ai")
        self.assertEqual(self.state.current, "size")

    def test_optionals_locked_until_deeper(self) -> None:
        self.settle_required()
        self.assertEqual(self.state.status, "offered")
        self.assertIsNone(creator.next_aspect(self.state))
        self.state.deeper = True
        self.assertEqual(creator.next_aspect(self.state).key, "occupants")

    def test_fill_open_generates_required_as_ai(self) -> None:
        self.llm.push(QUESTION)
        creator.ask(self.state)
        self.llm.push(r(purpose="a feast hall"))
        creator.answer(self.state, "feasts")
        # size/mood/light/objects still open -> Generate now fills them
        for key in ("size", "mood", "light", "objects"):
            if key == "objects":
                self.llm.push(r(objects=["trestle tables"]))
            else:
                self.llm.push(r(**{key: "filled by the ai"}))
        creator.fill_open(self.state)
        for key in REQUIRED_KEYS:
            self.assertNotIn(self.state.aspects[key].status, ("open", "skipped"))
        self.assertEqual(self.state.status, "offered")

    def test_after_source_fills_open_and_advances(self) -> None:
        src = InterviewSource(name="module notes",
                              notes={"light": ["two torch sconces"],
                                     "objects": ["a brazier", "chains"]})
        filled = creator.after_source(self.state, src)
        self.assertIn("light", filled)
        self.assertEqual(self.state.aspects["light"].status, "source")
        self.assertEqual(self.state.aspects["light"].note, "module notes")
        self.assertEqual(self.state.current, "purpose")  # purpose still first

    def test_after_source_never_touches_settled(self) -> None:
        self.state.aspects["purpose"].status = "yours"
        self.state.aspects["purpose"].value = "user's own purpose"
        src = InterviewSource(name="notes",
                              notes={"purpose": ["AI would overwrite this"]})
        creator.after_source(self.state, src)
        self.assertEqual(self.state.aspects["purpose"].value,
                         "user's own purpose")
        self.assertEqual(self.state.aspects["purpose"].status, "yours")

    def test_working_marker_cleared_when_ask_fails(self) -> None:
        self.llm.push(RuntimeError("backend down"))
        with self.assertRaises(creator.CreatorError):
            creator.ask(self.state)
        self.assertEqual(self.state.working, "")
        self.assertEqual(self.state.turns, [])
        self.assertEqual(self.state.calls, [])

    def test_local_steps_clear_a_stale_working_marker(self) -> None:
        """Live-pass lesson: skip/go-deeper are local (no model call) and
        once persisted the pre-step marker, deadlocking the interview."""
        self.llm.push(QUESTION)
        creator.ask(self.state)
        self.state.working = "Working on the interview..."
        creator.skip(self.state)
        self.assertEqual(self.state.working, "")
        self.state.working = "Working on the interview..."
        creator.go_deeper(self.state)
        self.assertEqual(self.state.working, "")

    def test_edit_becomes_yours_and_validates(self) -> None:
        creator.edit(self.state, "purpose", "a smuggler's cellar")
        self.assertEqual(self.state.aspects["purpose"].status, "yours")
        with self.assertRaises(creator.CreatorError):
            creator.edit(self.state, "objects", "not a list")
        with self.assertRaises(creator.CreatorError):
            creator.edit(self.state, "nope", "x")



class CompileTests(EngineTestCase):
    """R-5: compile prompt/intent and offline dry-run warnings."""

    def _ready_state(self) -> None:
        self.settle_required()
        self.state.deeper = True
        src = InterviewSource(
            name="module notes",
            notes={"occupants": ["two singers"],
                   "exits": ["a north door"]})
        creator.after_source(self.state, src)

    def test_compile_prompt_order_and_omissions(self) -> None:
        self.state.aspects["purpose"].status = "yours"
        self.state.aspects["purpose"].value = "a feast hall"
        self.state.aspects["mood"].status = "skipped"
        self.state.aspects["light"].status = "ai"
        self.state.aspects["light"].value = "candlelight"
        prompt = creator.compile_prompt(self.state)
        self.assertIn("What happens here: a feast hall.", prompt)
        self.assertIn("Light: candlelight.", prompt)
        self.assertNotIn("Mood", prompt)
        self.assertNotIn("Size", prompt)
        self.assertLess(prompt.index("What happens here"),
                        prompt.index("Light:"))

    def test_compile_prompt_list_joined(self) -> None:
        self.state.aspects["objects"].status = "yours"
        self.state.aspects["objects"].value = ["two long tables", "a hearth"]
        self.assertIn("Notable objects: two long tables; a hearth.",
                      creator.compile_prompt(self.state))

    def test_compile_intent_items_style_room_null(self) -> None:
        self._ready_state()
        intent = creator.compile_intent(self.state)
        self.assertIsInstance(intent, IntentOutput)
        self.assertIsNone(intent.room)
        two = next(i for i in intent.items if i.type == "long_tables")
        self.assertEqual(two.count, 2)
        self.assertTrue(intent.style)           # mood/light phrases

    def test_compile_intent_style_carries_full_sentences(self) -> None:
        """The mood/light/materials aspects are full sentences — the recorded
        intent must carry them whole, never mid-word fragments (a 40-char
        chop produced "A cool, ethereal glow that suggests floa")."""
        self._ready_state()
        mood = ("A cool, ethereal glow that suggests floating above the "
                "physical world")
        self.state.aspects["mood"].status = "yours"
        self.state.aspects["mood"].value = mood
        intent = creator.compile_intent(self.state)
        self.assertIn(mood, intent.style)
        # and the model validator keeps it too (the same chop lived there)
        IntentOutput.model_validate(intent.model_dump())
        self.assertIn(mood, intent.style)

    def test_compile_intent_none_without_items(self) -> None:
        self.assertIsNone(creator.compile_intent(self.state))

    def test_dry_run_warnings(self) -> None:
        catalog = {"chair": [], "table": ["trestle table"], "hearth": []}
        self.state.aspects["objects"].status = "yours"
        self.state.aspects["objects"].value = ["two chairs", "a crystal ball"]
        warnings = creator.dry_run(self.state, catalog=catalog)
        self.assertTrue(any("purpose is not settled" in w for w in warnings))
        self.assertTrue(any("crystal ball" in w for w in warnings))
        self.assertFalse(any("chairs" in w for w in warnings))

    def test_dry_run_matches_any_word_not_just_head(self) -> None:
        """Live-pass lesson: 'a sturdy round wooden table surrounded by
        mismatched stools' contains a known type (table) — the head-noun
        match warned anyway."""
        catalog = {"table": [], "stool": []}
        self.state.aspects["objects"].status = "yours"
        self.state.aspects["objects"].value = [
            "a sturdy round wooden table surrounded by mismatched stools"]
        warnings = creator.dry_run(self.state, catalog=catalog)
        self.assertEqual([w for w in warnings if "catalog" in w], [])

    def test_dry_run_clean_when_settled(self) -> None:
        self._ready_state()
        catalog = {"singer": [], "door": [], "table": [],
                    "hearth": []}
        self.assertEqual(creator.dry_run(self.state, catalog=catalog), [])


class SaveTests(EngineTestCase):
    """R-6: snapshot save, never overwrites, carries provenance."""

    def test_save_definition_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("JOTUNHEIM_USER_ROOT")
            os.environ["JOTUNHEIM_USER_ROOT"] = tmp
            try:
                self.settle_required()
                prompt = creator.compile_prompt(self.state)
                intent = creator.compile_intent(self.state)
                p1 = creator.save_definition("proj", self.state, prompt,
                                             intent)
                p2 = creator.save_definition("proj", self.state, prompt,
                                             intent)
                self.assertNotEqual(p1, p2)     # snapshot convention
                self.assertTrue(p1.exists() and p2.exists())
                doc = json.loads(p1.read_text(encoding="utf-8"))
                self.assertEqual(doc["title"], "Feast hall")
                self.assertIn("What happens here", doc["prompt"])
                self.assertEqual(doc["aspects"]["purpose"]["status"], "yours")
                self.assertIn("intent", doc)
            finally:
                if old is None:
                    os.environ.pop("JOTUNHEIM_USER_ROOT", None)
                else:
                    os.environ["JOTUNHEIM_USER_ROOT"] = old


class DescriptionWordBoundaryTests(unittest.TestCase):
    """WB-047 #47.4: the solver's description cut at 500 mid-word even after
    STYLE_MAX — the tail of a style sentence vanished letter by letter."""

    def test_long_styles_cut_at_a_word_boundary(self):
        from engine import creator

        st = creator.new_interview("t")
        long_style = ("a warm and inviting atmosphere with candles " * 8)[:200]
        for key in ("mood", "light", "materials"):
            st.aspects[key].status = "yours"
            st.aspects[key].value = long_style
        intent = IntentOutput(items=[IntentItem(type="table")],
                              style=[long_style] * 3)   # ~600 joined
        from engine.solver import solve_intent
        result = solve_intent(intent, user_prompt="a tavern")
        desc = result.scene_dict["description"]
        self.assertLessEqual(len(desc), 500)
        self.assertTrue(desc.endswith("…"))
        cut_word = desc.rsplit(" ", 2)[-2]
        self.assertTrue(cut_word.isalpha() or cut_word.endswith(","))  # whole word


if __name__ == "__main__":
    unittest.main()
