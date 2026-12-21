"""WB-047 #44 — the interview step/finalize concurrency fixes.

Offline: fake engine.creator.complete, a throwaway user root, and the real
async machinery (IsolatedAsyncioTestCase). The findings were Brian's
(Claude-reviewed): both-steps-succeed, double-finalize, prefix adoption,
and the dropped stream losing work."""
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

from engine import creator, interviews  # noqa: E402
from engine.llm import Generation  # noqa: E402


def _gen(text: str) -> Generation:
    return Generation(text=text, prompt="p", params={}, latency_ms=1,
                      stage="", attempt=0, seed=1)


def _q(text, options):
    return json.dumps({"question": text, "options": options})


def _r(**members):
    return json.dumps({"set": members})


class SlowLLM:
    """A fake complete() whose reply is delayed, so two steps genuinely
    overlap inside the executor."""

    def __init__(self, delay: float = 0.3):
        self.queue: list = []
        self.delay = delay

    def push(self, item) -> None:
        self.queue.append(item)

    def __call__(self, prompt, **kw):
        import time
        time.sleep(self.delay)
        if not self.queue:
            raise AssertionError("fake LLM ran dry")
        return _gen(self.queue.pop(0))


class Fix44Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._saved = os.environ.get("JOTUNHEIM_USER_ROOT")
        os.environ["JOTUNHEIM_USER_ROOT"] = self._tmp.name
        self._orig_complete = creator.complete
        self.llm = SlowLLM()
        creator.complete = self.llm

    def tearDown(self) -> None:
        creator.complete = self._orig_complete
        if self._saved is None:
            os.environ.pop("JOTUNHEIM_USER_ROOT", None)
        else:
            os.environ["JOTUNHEIM_USER_ROOT"] = self._saved
        self._tmp.cleanup()

    def _iid(self, title: str) -> str:
        iid, _ = interviews.new_draft(title)
        return iid

    @staticmethod
    async def _collect(gen, limit: int = 30) -> list[dict]:
        out = []
        for _ in range(limit):
            try:
                out.append(await gen.__anext__())
            except StopAsyncIteration:
                break
        return out

    # ---- 1. two concurrent answers: the second is refused, work kept ----
    async def test_two_concurrent_steps_the_second_is_refused(self):
        iid = self._iid("t")
        self.llm.push(_r(purpose="a feast hall"))
        st = interviews.load(iid)
        st.current = "purpose"        # the answer records into this aspect
        interviews.store(iid, st)

        async def run_answer(text):
            return await self._collect(
                interviews.step(iid, lambda st: creator.answer(st, text),
                                "answer"))

        first, second = await asyncio.gather(
            run_answer("a feast hall"), run_answer("a feast hall too"))
        kinds = {("result" in [e["type"] for e in first]),
                 ("error" in [e["type"] for e in second])}
        self.assertEqual(kinds, {True})
        self.assertIn("already running", " ".join(
            e.get("error", "") for e in second))
        st = interviews.load(iid)
        self.assertEqual(st.aspects["purpose"].value, "a feast hall")
        self.assertEqual(st.working, "")

    # ---- 2. a dropped stream still stores the step (R-7.4) --------------
    async def test_dropped_stream_still_stores_the_step(self):
        iid = self._iid("t")
        self.llm.push(_r(purpose="a feast hall"))
        st = interviews.load(iid)
        st.current = "purpose"
        interviews.store(iid, st)
        gen = interviews.step(iid, lambda st: creator.answer(st, "feasts"),
                              "answer")
        await gen.__anext__()            # start
        await gen.__anext__()            # first tick (the fake LLM sleeps)
        await gen.aclose()               # the client goes away mid-step
        # the detached job finishes and stores, even with no stream left
        for _ in range(50):
            st = interviews.load(iid)
            if st.aspects["purpose"].value == "a feast hall" and not st.working:
                break
            await asyncio.sleep(0.1)
        st = interviews.load(iid)
        self.assertEqual(st.aspects["purpose"].value, "a feast hall")
        self.assertEqual(st.working, "")

    # ---- 3. double finalize: one generation, the second refused ---------
    async def test_double_finalize_is_refused(self):
        iid = self._iid("t")
        for key, value in (("purpose", "a hall"), ("size", "10 by 10 meters"),
                           ("mood", "calm"), ("light", "torches"),
                           ("objects", ["a table"])):
            self.state_set(iid, key, value)
        submitted = []

        async def submit(text, mode, seed=None, project_title="",
                         project_dir=""):
            submitted.append(project_title)
            await asyncio.sleep(0.2)
            return {"id": "gen-1"}

        async def run_gen():
            return await self._collect(interviews.finalize(
                iid, submit, ""))

        first, second = await asyncio.gather(run_gen(), run_gen())
        self.assertEqual(["result" in [e["type"] for e in first],
                          "error" in [e["type"] for e in second]], [True, True])
        self.assertEqual(len(submitted), 1)

    def state_set(self, iid, key, value):
        st = interviews.load(iid)
        st.aspects[key].status = "yours"
        st.aspects[key].value = value
        interviews.store(iid, st)

    # ---- 4. finalize adopts the EXACT slug, never a prefix twin ---------
    async def test_finalize_adopts_the_exact_slug_only(self):
        import userdata

        brawl = userdata.user_root() / "tavern-brawl-at-dawn-20260101"
        (brawl / "definitions").mkdir(parents=True)
        (brawl / "interview.json").write_text(
            '{"keep": "me — a live interview of the brawl project"}')
        iid = self._iid("Tavern")
        for key, value in (("purpose", "a tavern"), ("size", "10 by 8"),
                           ("mood", "rowdy"), ("light", "candles"),
                           ("objects", ["a bar"])):
            self.state_set(iid, key, value)

        async def submit(text, mode, seed=None, project_title="",
                         project_dir=""):
            return {"id": "gen-1"}

        evs = await self._collect(interviews.finalize(iid, submit, ""))
        result = next(e for e in evs if e["type"] == "result")
        project_id = result["project_id"]
        self.assertTrue(project_id.startswith("tavern-"))
        self.assertNotEqual(project_id, "tavern-brawl-at-dawn-20260101")
        # the brawl project's files are untouched
        self.assertEqual(
            (brawl / "interview.json").read_text(),
            '{"keep": "me — a live interview of the brawl project"}')


if __name__ == "__main__":
    unittest.main()
