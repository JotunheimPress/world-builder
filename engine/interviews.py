"""WB-043: the guided scene interview as an `/api/v1` resource.

Design: `docs/design-wb-043-external-interviews.md`; spec:
`docs/spec-wb-043-external-interviews.md`. Any client (Mythwarden) walks
the LLM-assisted interview over the API: start → next/answer (SSE) →
edit/deeper → generate, which compiles the definition deterministically,
adopts a project folder, and hands off to a normal WB-042 generation job.

Everything routes through `engine.creator` — the same functions and state
shape the page's BFF uses (spec R-7.1: one code path). State lives in the
drafts area until finalize adopts it into a project folder (spec R-5)."""
from __future__ import annotations

import asyncio
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import AsyncIterator, Callable

from engine.api import Problem

_DRAFT_ID = re.compile(r"^i-[0-9a-f]{12}$")
TICK_SECONDS = 10.0
_STEP_LOCK = threading.Lock()     # same-client step serialization; the GPU
# turn (engine.gpu) is the real cross-client lane


def drafts_root() -> Path:
    import userdata

    return userdata.user_root() / "drafts"


def draft_dir(iid: str) -> Path:
    if not _DRAFT_ID.match(iid or ""):
        raise Problem("not-found", "no such interview")
    d = drafts_root() / iid
    if not d.is_dir():
        raise Problem("not-found", "no such interview")
    return d


def labels() -> dict:
    """SCENE_KIND as the aspect key -> label/shape/required table."""
    from engine.creator import SCENE_KIND

    return {a.key: {"label": a.label, "shape": a.shape,
                    "required": a.required} for a in SCENE_KIND}


def new_draft(title: str) -> tuple:
    """R-1.1 — a fresh interview in the drafts area; `(id, state)`."""
    from engine.creator import new_interview

    d = drafts_root() / ("i-" + uuid.uuid4().hex[:12])
    d.mkdir(parents=True, exist_ok=True)
    st = new_interview(title=title)
    _store(d, st)
    return d.name, st


def _store(d: Path, st) -> None:
    (d / "interview.json").write_text(st.model_dump_json(),
                                      encoding="utf-8")


def load(iid: str):
    """R-1.2 — the draft's state, or `not-found`."""
    from models.interview import Interview

    path = draft_dir(iid) / "interview.json"
    if not path.is_file():
        raise Problem("not-found", "no such interview")
    try:
        return Interview.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — unreadable state is a missing resource
        raise Problem("not-found", "no such interview") from None


def store(iid: str, st) -> None:
    _store(draft_dir(iid), st)


def delete(iid: str) -> None:
    """R-1.3 — the draft folder goes with the interview."""
    shutil.rmtree(draft_dir(iid))


def adopt(iid: str, project_dir: str) -> None:
    """R-5.2 — finalize: the draft state moves into the project folder and
    becomes the page's own interview state (one truth)."""
    from engine.creator import store_state

    st = load(iid)
    store_state(project_dir, st)
    shutil.rmtree(drafts_root() / iid, ignore_errors=True)


def review(iid: str) -> dict:
    """R-4.4 — the compiled prompt for the caller to edit before the
    generate (no model call: the compile is deterministic)."""
    st = check_step(iid)
    from engine.creator import compile_prompt

    return {"id": iid, "prompt": compile_prompt(st),
            "state": st.model_dump(), "labels": labels()}


def check_step(iid: str):
    """The pre-stream validation (a Problem raised inside a streaming
    generator can't become problem+json — the routes call this BEFORE
    opening the SSE response)."""
    st = load(iid)
    if st.status == "saved":
        raise Problem("refused", "this interview is already finalized")
    return st


async def step(iid: str, fn: Callable, kind: str) -> AsyncIterator[dict]:
    """One model-backed step (spec R-2), the page's `_step` pattern:
    persist the in-flight marker, run the sync creator call on the
    executor under the step lock, hold the process GPU turn, stream
    start/tick, end with result (state+labels) or error. A step on a
    finalized interview answers `refused` (R-4.3)."""
    from engine import creator, gpu

    loop = asyncio.get_running_loop()
    st = load(iid)
    if st.status == "saved":
        raise Problem("refused", "this interview is already finalized")
    if st.working and _STEP_LOCK.locked():
        yield {"type": "error",
               "error": f"a step is already running ({st.working})"}
        return
    yield {"type": "start", "kind": kind}
    box: dict = {}

    def work() -> None:
        try:
            box["value"] = fn(st)
        except Exception as e:  # noqa: BLE001 — surfaced as the error event
            box["error"] = e

    def guarded() -> None:
        with _STEP_LOCK:
            work()

    st.working = "Working on the interview…"
    store(iid, st)
    t0 = time.monotonic()
    async with gpu.turn():
        task = loop.run_in_executor(None, guarded)
        while True:
            try:
                await asyncio.wait_for(asyncio.shield(task),
                                       timeout=TICK_SECONDS)
                break
            except asyncio.TimeoutError:
                yield {"type": "tick",
                       "elapsed": round(time.monotonic() - t0, 1)}
    st.working = ""
    store(iid, st)
    elapsed = round(time.monotonic() - t0, 1)
    if "error" in box:
        yield {"type": "error", "error": str(box["error"]), "elapsed": elapsed}
    else:
        yield {"type": "result", "elapsed": elapsed,
               "state": st.model_dump(), "labels": labels()}


async def finalize(iid: str, submit: Callable,
                   given_prompt: str = "") -> AsyncIterator[dict]:
    """R-4 — the generate verb's stream: fill what is still open (npc_maker
    semantics, provenance `ai`), compile prompt+intent deterministically,
    adopt the project folder, save the definition, submit the generation.
    The terminal event carries `generation_id` + `project_id`."""
    from engine import creator, gpu

    st = load(iid)
    if st.status == "saved":
        raise Problem("refused", "this interview is already finalized")
    loop = asyncio.get_running_loop()
    yield {"type": "start", "kind": "generate"}
    box: dict = {}

    def work() -> None:
        try:
            creator.fill_open(st)
            # R-4.4: the caller's edited prompt generates and is what the
            # definition saves (WB-040 R-7c semantics); None = compile
            box["prompt"] = given_prompt if given_prompt else creator.compile_prompt(st)
            box["intent"] = creator.compile_intent(st)
        except Exception as e:  # noqa: BLE001
            box["error"] = e

    def guarded() -> None:
        with _STEP_LOCK:
            work()

    t0 = time.monotonic()
    async with gpu.turn():
        task = loop.run_in_executor(None, guarded)
        while True:
            try:
                await asyncio.wait_for(asyncio.shield(task),
                                       timeout=TICK_SECONDS)
                break
            except asyncio.TimeoutError:
                yield {"type": "tick",
                       "elapsed": round(time.monotonic() - t0, 1)}
    elapsed = round(time.monotonic() - t0, 1)
    if "error" in box:
        yield {"type": "error", "error": str(box["error"]), "elapsed": elapsed}
        return
    st.working = ""
    st.status = "saved"
    prompt = box["prompt"]
    intent = box["intent"]
    import userdata

    project_id = userdata.mint_project_dir(st.title or "scene")
    creator.store_state(project_id, st)
    shutil.rmtree(drafts_root() / iid, ignore_errors=True)
    path = creator.save_definition(project_id, st, prompt, intent)
    # the interview's title is the project: the runner's payload carries it,
    # so the drawio/build/export mint lands in THIS folder (the split-brain
    # bug: the definition here, the build in a scene-named twin project)
    gen = await submit(prompt, "prompt", None, st.title or "")
    yield {"type": "result", "elapsed": elapsed,
           "generation_id": (gen or {}).get("id"),
           "project_id": project_id,
           "definition": str(path),
           "state": st.model_dump(), "labels": labels()}

