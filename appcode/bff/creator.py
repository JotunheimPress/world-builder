"""Creator BFF (WB-040 spec R-7) — the guided scene interview's transport.

Plain request/response for the cheap steps (state, edit, review, save);
``@bff_stream`` for the model-backed steps (ask, answer, source) — the
heartbeat ``tick`` pattern from ``bff.generate``, since a cold model load
can outrun pytincture's 30 s idle cap.

Holds nothing between calls (pytincture re-executes this module per call):
the live interview state lives at ``<project>/interview.json`` (spec
R-7.1), written before and after every step so a closed page never loses
one (R-7.4 — the npc_maker 2026-11-12 lesson).

``_STEP_LOCK`` serializes the interview's model calls (R-7.2): one step on
the GPU at a time. It is acquired on the executor thread — never in the
event loop. When WB-039 lands its process-wide GPU turn, this lock joins
that regime.
"""
from __future__ import annotations

import asyncio
import re
import threading
import time

from pytincture.dataclass import backend_for_frontend, bff_stream

_TICK_SECONDS = 10.0  # well under the 30 s idle cap

_STEP_LOCK = threading.Lock()

_PROJECT_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _check_project(project_dir: str) -> str:
    """A project folder name — one path segment under the user root, so a
    crafted name cannot walk out of the user data root."""
    d = (project_dir or "").strip()
    if not d or ".." in d or not _PROJECT_OK.fullmatch(d):
        raise ValueError("bad project folder name")
    return d


def _labels() -> dict:
    """Aspect key -> label/shape, so the page never hardcodes the kind."""
    from engine.creator import SCENE_KIND

    return {a.key: {"label": a.label, "shape": a.shape}
            for a in SCENE_KIND}


@backend_for_frontend
class Creator:

    # ------------------------------------------------------------------
    # plain request/response steps
    # ------------------------------------------------------------------
    async def begin(self, title: str = "") -> dict:
        """Start (or resume) the interview for the Title's project — the
        same mint/reuse rule as the project folder itself (R-7.1/D-8)."""
        import userdata

        from engine import creator

        name = (title or "").strip() or "scene"
        try:
            d = userdata.mint_project_dir(name)
            st = creator.load_state(d)
            if st is None:
                st = creator.new_interview(title=name)
                creator.store_state(d, st)
        except (creator.CreatorError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "project_dir": d, "state": st.model_dump(),
                "labels": _labels()}

    async def state(self, project_dir: str, title: str = "") -> dict:
        """The interview state; starts one when none exists (R-7.1)."""
        from engine import creator

        try:
            d = _check_project(project_dir)
            st = creator.load_state(d)
            if st is None:
                st = creator.new_interview(title=title or "")
                creator.store_state(d, st)
        except (creator.CreatorError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "state": st.model_dump(), "labels": _labels()}

    async def edit(self, project_dir: str, key: str, value) -> dict:
        """A hand edit from the draft panel — it becomes the user's own."""
        from engine import creator

        try:
            d = _check_project(project_dir)
            st = creator.load_state(d)
            if st is None:
                return {"ok": False, "error": "no interview here yet."}
            creator.edit(st, key, value)
            creator.store_state(d, st)
        except (creator.CreatorError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "state": st.model_dump(), "labels": _labels()}

    async def review(self, project_dir: str) -> dict:
        """Compile + dry-run for the review page — no LLM, no state change
        (spec R-5/R-7.3: Save always stops for review first)."""
        from engine import creator

        try:
            d = _check_project(project_dir)
            st = creator.load_state(d)
            if st is None:
                return {"ok": False, "error": "no interview here yet."}
            prompt = creator.compile_prompt(st)
            intent = creator.compile_intent(st)
            warnings = creator.dry_run(st)
        except creator.CreatorError as e:
            return {"ok": False, "error": str(e)}
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "prompt": prompt,
                "intent": (intent.model_dump() if intent else None),
                "warnings": warnings, "state": st.model_dump(),
                "labels": _labels()}

    async def save(self, project_dir: str) -> dict:
        """Write the definition file (snapshot convention) and mark the
        interview saved (spec R-6/R-7.3)."""
        from engine import creator

        try:
            d = _check_project(project_dir)
            st = creator.load_state(d)
            if st is None:
                return {"ok": False, "error": "no interview here yet."}
            prompt = creator.compile_prompt(st)
            intent = creator.compile_intent(st)
            path = creator.save_definition(d, st, prompt, intent)
            st.status = "saved"
            creator.store_state(d, st)
        except (creator.CreatorError, ValueError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(path), "prompt": prompt,
                "state": st.model_dump(), "labels": _labels()}


    # ------------------------------------------------------------------
    # model-backed steps — streams (R-7.2 lock, R-7.4 persistence)
    # ------------------------------------------------------------------
    @bff_stream()
    async def ask(self, project_dir: str, seed=None):
        from engine import creator

        async for ev in self._step(
                project_dir, lambda st, d: creator.ask(st, seed=seed), "ask"):
            yield ev

    @bff_stream()
    async def answer(self, project_dir: str, text: str = "",
                     action: str = "answer", seed=None):
        from engine import creator

        def fn(st, d) -> None:
            if action == "decide":
                creator.decide(st, seed=seed)
            elif action == "skip":
                creator.skip(st)
            elif action == "deeper":
                creator.go_deeper(st)
            elif action == "generate":
                creator.fill_open(st, seed=seed)
            else:
                creator.answer(st, text or "", seed=seed)

        async for ev in self._step(project_dir, fn, action):
            yield ev

    @bff_stream()
    async def source(self, project_dir: str, name: str, text: str,
                     seed=None):
        from engine import creator

        def fn(st, d):
            src = creator.digest_source(st, name or "source.txt",
                                        text or "", seed=seed)
            creator.save_source_text(d, src, text or "")
            return src

        async for ev in self._step(project_dir, fn, "source"):
            yield ev

    # ------------------------------------------------------------------
    async def _step(self, project_dir: str, fn, kind: str):
        """One interview step, the bff.generate pattern: validate, persist
        the in-flight marker, run under the step lock on the executor,
        persist the result. A failed step leaves the stored state clean
        (the engine guarantees byte-identical state on failure)."""
        from engine import creator

        loop = asyncio.get_running_loop()
        try:
            d = _check_project(project_dir)
        except ValueError as e:
            yield {"type": "error", "error": str(e)}
            return
        try:
            st = creator.load_state(d)
        except creator.CreatorError as e:
            yield {"type": "error", "error": str(e)}
            return
        if st is None:
            yield {"type": "error",
                   "error": "no interview here yet — start one first."}
            return
        if st.working:
            yield {"type": "error",
                   "error": f"a step is already running ({st.working}) — "
                            "wait for it or reopen the page."}
            return
        yield {"type": "start", "kind": kind}
        box: dict = {}

        def work() -> None:
            try:
                box["value"] = fn(st, d)
            except Exception as e:  # noqa: BLE001 — surfaced as the error event
                box["error"] = e

        def guarded() -> None:
            with _STEP_LOCK:
                work()

        # persist the in-flight marker BEFORE the call (R-7.4): the engine
        # overwrites it with its own label at step entry
        st.working = st.working or "Working on the interview..."
        creator.store_state(d, st)
        t0 = time.monotonic()
        task = loop.run_in_executor(None, guarded)
        while True:
            try:
                await asyncio.wait_for(asyncio.shield(task),
                                       timeout=_TICK_SECONDS)
                break
            except asyncio.TimeoutError:
                yield {"type": "tick",
                       "elapsed": round(time.monotonic() - t0, 1)}
        creator.store_state(d, st)
        elapsed = round(time.monotonic() - t0, 1)
        if "error" in box:
            yield {"type": "error", "error": str(box["error"]),
                   "elapsed": elapsed}
        else:
            yield {"type": "result", "elapsed": elapsed,
                   "state": st.model_dump(), "labels": _labels()}
