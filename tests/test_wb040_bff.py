"""WB-040 BFF tests — the Creator transport against a fake backend.

Drives the real ``appcode/bff/creator.Creator`` the way the page does
(``async for ev in Creator().ask(...)``), with ``engine.creator.complete``
replaced by the fake LLM and the user data root pointed at a tmp dir.
Covers spec R-7.1 (state persistence), R-7.4 (in-flight marker survives,
never loses a step), and the step-lock discipline.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "appcode"))

from engine import creator  # noqa: E402
from engine.llm import Generation  # noqa: E402

QUESTION = json.dumps({"question": "What happens here?",
                       "options": ["A feast hall", "A guard post"]})
RECORD = json.dumps({"set": {"purpose": "a feast hall"}})
DIGEST = json.dumps({"set": {"light": "two torch sconces",
                             "objects": ["a brazier", "chains"]}})


def _gen(text: str) -> Generation:
    return Generation(text=text, prompt="p", params={}, latency_ms=1,
                      stage="", attempt=0, seed=1)


class FakeLLM:
    def __init__(self) -> None:
        self.queue: list = []
        self.prompts: list[str] = []

    def push(self, item) -> None:
        self.queue.append(item)

    def __call__(self, prompt, base_url="http://x:5001", **kw):
        self.prompts.append(prompt)
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return _gen(item)


class BffTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.llm = FakeLLM()
        self._orig_complete = creator.complete
        creator.complete = self.llm
        self._tmp = tempfile.TemporaryDirectory()
        self._old_root = os.environ.get("JOTUNHEIM_USER_ROOT")
        os.environ["JOTUNHEIM_USER_ROOT"] = self._tmp.name
        from bff.creator import Creator
        self.creator = Creator()
        self.project = "testproj"

    def tearDown(self) -> None:
        creator.complete = self._orig_complete
        if self._old_root is None:
            os.environ.pop("JOTUNHEIM_USER_ROOT", None)
        else:
            os.environ["JOTUNHEIM_USER_ROOT"] = self._old_root
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------
    def start(self) -> dict:
        return asyncio.run(self.creator.state(self.project, "Feast hall"))

    def stream(self, coro_fn) -> list[dict]:
        async def run():
            return [ev async for ev in coro_fn()]
        return asyncio.run(run())

    def drive_one(self) -> None:
        """ask + answer purpose, the BFF way."""
        self.llm.push(QUESTION)
        evs = self.stream(lambda: self.creator.ask(self.project))
        self.assertEqual(evs[-1]["type"], "result")
        self.llm.push(RECORD)
        evs = self.stream(
            lambda: self.creator.answer(self.project, "a feast hall"))
        self.assertEqual(evs[-1]["type"], "result")

class CreatorBffTests(BffTestCase):
    def test_state_starts_and_persists(self) -> None:
        out = self.start()
        self.assertTrue(out["ok"])
        self.assertEqual(out["state"]["title"], "Feast hall")
        path = (Path(self._tmp.name) / "world-builder" / self.project
                / "interview.json")
        self.assertTrue(path.is_file())
        # second call resumes the SAME interview (R-7.4)
        again = asyncio.run(self.creator.state(self.project))
        self.assertEqual(again["state"]["id"], out["state"]["id"])

    def test_state_rejects_bad_project_dir(self) -> None:
        out = asyncio.run(self.creator.state("../escape"))
        self.assertFalse(out["ok"])

    def test_ask_and_answer_round_trip(self) -> None:
        self.start()
        self.drive_one()
        st = self.start()["state"]
        self.assertEqual(st["aspects"]["purpose"]["status"], "yours")
        self.assertEqual(st["current"], "size")

    def test_failed_step_leaves_clean_stored_state(self) -> None:
        self.start()
        self.llm.push(RuntimeError("backend down"))
        evs = self.stream(lambda: self.creator.ask(self.project))
        self.assertEqual(evs[-1]["type"], "error")
        st = self.start()["state"]
        self.assertEqual(st["working"], "")      # marker cleared on disk
        self.assertEqual(st["turns"], [])
        self.assertEqual(st["calls"], [])        # nothing logged on failure

    def test_in_flight_step_blocks_parallel_steps(self) -> None:
        """R-7.4, amended 2026-12-07: the STEP LOCK is authoritative — a
        step in flight (lock held) refuses parallel steps; a stored marker
        without a held lock is stale and is overwritten instead."""
        from engine.creator import store_state, load_state
        from bff import creator as bff_module
        self.start()
        st = load_state(self.project)
        st.working = "Asking about the purpose..."
        store_state(self.project, st)
        self.llm.push(QUESTION)
        lock = bff_module._STEP_LOCK
        acquired = lock.acquire(blocking=False)
        try:
            evs = self.stream(lambda: self.creator.ask(self.project))
            self.assertEqual(evs[-1]["type"], "error")
            self.assertIn("already running", evs[-1]["error"])
        finally:
            if acquired:
                lock.release()

    def test_source_digest_fills_and_saves_text(self) -> None:
        self.start()
        self.llm.push(DIGEST)
        evs = self.stream(
            lambda: self.creator.source(self.project, "module notes",
                                        "The room is lit by torch sconces."))
        self.assertEqual(evs[-1]["type"], "result")
        st = self.start()["state"]
        self.assertEqual(st["aspects"]["light"]["status"], "source")
        self.assertEqual(st["aspects"]["light"]["note"], "module notes")
        self.assertEqual(len(st["sources"]), 1)
        text_dir = (Path(self._tmp.name) / "world-builder" / self.project
                    / "interview_sources")
        self.assertEqual(len(list(text_dir.glob("*.txt"))), 1)

    def test_answer_actions_dispatch(self) -> None:
        self.start()
        self.drive_one()
        evs = self.stream(
            lambda: self.creator.answer(self.project, action="skip"))
        self.assertEqual(evs[-1]["type"], "result")
        st = self.start()["state"]
        self.assertEqual(st["aspects"]["size"]["status"], "skipped")
        self.assertEqual(st["current"], "mood")

    def test_review_compiles_without_llm(self) -> None:
        self.start()
        self.drive_one()
        out = asyncio.run(self.creator.review(self.project))
        self.assertTrue(out["ok"])
        self.assertIn("What happens here", out["prompt"])
        self.assertTrue(any("size is not settled" in w
                            for w in out["warnings"]))
        # review never calls the model: no prompts beyond drive_one's
        self.assertEqual(len(self.llm.prompts), 2)   # 1 ask + 1 record

    def test_save_writes_definition_and_marks_saved(self) -> None:
        self.start()
        self.drive_one()
        out = asyncio.run(self.creator.save(self.project))
        self.assertTrue(out["ok"])
        self.assertTrue(Path(out["path"]).is_file())
        st = self.start()["state"]
        self.assertEqual(st["status"], "saved")
        self.assertIn("What happens here", out["prompt"])


if __name__ == "__main__":
    unittest.main()


class ResumeAndStartOverTests(BffTestCase):
    """R-7b: cold-load discovery (pending) and Start over (archive +
    fresh), the owner's browser-pass decisions of 2026-12-07."""

    def test_pending_lists_only_unfinished(self) -> None:
        self.project = "proj-a"
        self.start()
        self.drive_one()
        self.project = "proj-b"
        self.start()
        out = asyncio.run(self.creator.pending())
        self.assertTrue(out["ok"])
        names = {i["project_dir"] for i in out["interviews"]}
        self.assertIn("proj-a", names)
        self.assertIn("proj-b", names)
        # a saved interview is done — never listed
        asyncio.run(self.creator.save("proj-b"))
        out = asyncio.run(self.creator.pending())
        names = {i["project_dir"] for i in out["interviews"]}
        self.assertNotIn("proj-b", names)

    def test_pending_reports_progress(self) -> None:
        self.start()
        self.drive_one()
        out = asyncio.run(self.creator.pending())
        row = next(i for i in out["interviews"]
                   if i["project_dir"] == self.project)
        self.assertEqual(row["settled"], 1)
        self.assertEqual(row["status"], "asking")
        self.assertEqual(row["title"], "Feast hall")

    def test_start_over_archives_and_freshens(self) -> None:
        self.start()
        self.drive_one()
        before = self.start()["state"]
        self.assertEqual(len(before["turns"]), 2)
        out = asyncio.run(self.creator.start_over(self.project))
        self.assertTrue(out["ok"])
        fresh = out["state"]
        self.assertEqual(fresh["turns"], [])
        self.assertEqual(fresh["status"], "asking")
        self.assertEqual(fresh["title"], before["title"])
        self.assertNotEqual(fresh["id"], before["id"])
        # the old draft is archived beside the state file, never deleted
        d = (Path(self._tmp.name) / "world-builder" / self.project)
        self.assertTrue(list(d.glob("interview-*.json")))
        self.assertTrue((d / "interview.json").is_file())

    def test_stale_marker_does_not_block_a_step(self) -> None:
        """The stored marker is advisory: with no step actually holding
        the lock, a stale marker is overwritten and the step proceeds."""
        from engine.creator import store_state, load_state
        self.start()
        st = load_state(self.project)
        st.working = "Working on the interview..."
        store_state(self.project, st)
        self.llm.push(QUESTION)
        evs = self.stream(lambda: self.creator.ask(self.project))
        self.assertEqual(evs[-1]["type"], "result")

    def test_save_uses_an_edited_prompt(self) -> None:
        """R-7c: the review box is editable; the edited text is what the
        definition file records."""
        self.start()
        self.drive_one()
        out = asyncio.run(self.creator.save(self.project,
                                            "edited prompt text"))
        self.assertTrue(out["ok"])
        doc = json.loads(Path(out["path"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["prompt"], "edited prompt text")

    def test_labels_carry_the_required_flag(self) -> None:
        """R-7c: the progress line needs to know which aspects are the
        Standard set and which are the Go deeper set."""
        out = asyncio.run(self.creator.state(self.project, "Feast hall"))
        self.assertTrue(out["labels"]["purpose"]["required"])
        self.assertFalse(out["labels"]["materials"]["required"])

    def test_saved_interviews_are_completed_and_findable(self) -> None:
        """R-7d: a saved interview must not vanish from the UI — it shows
        in pending()'s completed list with its definition, can be reopened
        (back to offered) and can generate from its definition."""
        self.start()
        self.drive_one()
        saved = asyncio.run(self.creator.save(self.project))
        out = asyncio.run(self.creator.pending())
        names = {i["project_dir"] for i in out["interviews"]}
        self.assertNotIn(self.project, names)
        comp = {c["project_dir"]: c for c in out["completed"]}
        self.assertIn(self.project, comp)
        self.assertTrue(comp[self.project]["definition"])
        # reopen: back to offered, values intact
        out = asyncio.run(self.creator.reopen(self.project))
        self.assertTrue(out["ok"])
        st = self.start()["state"]
        self.assertEqual(st["status"], "offered")
        self.assertEqual(st["aspects"]["purpose"]["status"], "yours")
        # generate-from-definition: the saved prompt comes back
        out = asyncio.run(self.creator.definition_prompt(self.project))
        self.assertTrue(out["ok"])
        self.assertIn("What happens here", out["prompt"])

    def test_reopen_refuses_a_live_interview(self) -> None:
        self.start()
        out = asyncio.run(self.creator.reopen(self.project))
        self.assertFalse(out["ok"])
        self.assertIn("saved", out["error"])

    def test_start_over_rejects_bad_project(self) -> None:
        out = asyncio.run(self.creator.start_over("../escape"))
        self.assertFalse(out["ok"])
