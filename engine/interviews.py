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
    opening the SSE response). WB-047 #44.1: a step in flight also refuses
    here, so a hand edit (PUT aspects) during a step cannot overwrite the
    state the step is about to store."""
    st = load(iid)
    if st.status == "saved":
        raise Problem("refused", "this interview is already finalized")
    if st.working and _STEP_LOCK.locked():
        raise Problem("conflict",
                      f"a step is already running ({st.working}) — try again "
                      "when it finishes")
    return st


async def step(iid: str, fn: Callable, kind: str) -> AsyncIterator[dict]:
    """One model-backed step (spec R-2, WB-047 #44.1/#44.4): the lock is
    acquired ATOMICALLY before anything is yielded, and the whole job —
    GPU turn, model call, store — runs as a detached task that outlives a
    dropped stream (R-7.4, the page BFF's own rule). A second step while
    one is in flight is refused, never queued into a stale overwrite."""
    from engine import gpu

    st = load(iid)
    if st.status == "saved":
        yield {"type": "error", "error": "this interview is already finalized"}
        return
    if not _STEP_LOCK.acquire(blocking=False):
        yield {"type": "error",
               "error": f"a step is already running ({st.working or 'another step'})"}
        return
    yield {"type": "start", "kind": kind}
    st.working = "Working on the interview…"
    store(iid, st)          # the in-flight marker is on disk before any await
    t0 = time.monotonic()
    done = asyncio.Event()
    box: dict = {}

    def guarded() -> None:
        """The executor body: run the step, then persist — even when the
        stream that started it is gone (a vanished draft must not hide the
        outcome; R-3.8 keeps the state unchanged on failure)."""
        try:
            box["value"] = fn(st)
        except Exception as e:  # noqa: BLE001 — surfaced as the error event
            box["error"] = str(e)
        st.working = ""
        try:
            store(iid, st)
        except Exception:  # noqa: BLE001 — the draft may already be adopted
            pass

    async def job() -> None:
        try:
            async with gpu.turn():
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, guarded)
        except Exception as e:  # noqa: BLE001 — turn/executor failures surface
            box["error"] = str(e)
            st.working = ""
            try:
                store(iid, st)
            except Exception:
                pass
        finally:
            _STEP_LOCK.release()
            done.set()

    task = asyncio.create_task(job())
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)

    # the stream reports while the job lives; if the client goes away the
    # GeneratorExit ends this generator and the job carries on untouched
    while not done.is_set():
        try:
            await asyncio.wait_for(asyncio.shield(done.wait()),
                                   timeout=TICK_SECONDS)
        except asyncio.TimeoutError:
            yield {"type": "tick", "elapsed": round(time.monotonic() - t0, 1)}
    elapsed = round(time.monotonic() - t0, 1)
    if box.get("error"):
        yield {"type": "error", "error": box["error"], "elapsed": elapsed}
    else:
        st = load(iid)      # the worker stored the mutated state — one truth
        yield {"type": "result", "elapsed": elapsed,
               "state": st.model_dump(), "labels": labels()}


_RUNNING: set = set()        # strong refs so in-flight jobs are never GC'd


def step_in_flight() -> bool:
    """WB-047 #44.1: true while a step holds the lock — the page BFF has its
    own lock object, so this is the API-side authority for hand edits."""
    return _STEP_LOCK.locked()


async def finalize(iid: str, submit: Callable,
                   given_prompt: str = "") -> AsyncIterator[dict]:
    """R-4 — the generate verb's stream (WB-047 #44.2/#44.3/#44.4): the lock
    and the in-flight marker are taken atomically up front (a double-generate
    is refused, not queued twice), and the whole job — fill, adopt, submit —
    runs as a detached task that completes even if the stream drops."""
    from engine import creator, gpu

    st = load(iid)
    if st.status == "saved":
        yield {"type": "error", "error": "this interview is already finalized"}
        return
    if not _STEP_LOCK.acquire(blocking=False):
        yield {"type": "error",
               "error": f"a step is already running ({st.working or 'another'})"}
        return
    yield {"type": "start", "kind": "generate"}
    st.working = "Finalizing…"
    store(iid, st)
    t0 = time.monotonic()
    done = asyncio.Event()
    box: dict = {"state": None, "project_id": None,
                 "generation_id": None, "definition": None}

    def work() -> None:
        creator.fill_open(st)
        # R-4.4: the caller's edited prompt generates and is what the
        # definition saves (WB-040 R-7c semantics); None = compile
        box["prompt"] = given_prompt if given_prompt else creator.compile_prompt(st)
        box["intent"] = creator.compile_intent(st)

    async def job() -> None:
        try:
            async with gpu.turn():
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, work)
            # the adopt+submit move AFTER the GPU turn, inside the job: a
            # dropped stream can no longer strand the interview half-adopted
            st.working = ""
            st.status = "saved"
            import userdata

            project_id = userdata.mint_project_dir(st.title or "scene")
            creator.store_state(project_id, st)
            shutil.rmtree(drafts_root() / iid, ignore_errors=True)
            path = creator.save_definition(project_id, st, box["prompt"],
                                           box["intent"])
            # the interview's title is the project: the runner's payload
            # carries it, so the drawio/build/export mint lands in THIS folder
            gen = await submit(box["prompt"], "prompt", None, st.title or "")
            box["generation_id"] = (gen or {}).get("id")
            box["project_id"] = project_id
            box["definition"] = str(path)
            box["state"] = st.model_dump()
        except Exception as e:  # noqa: BLE001 — surfaced as the error event
            box["error"] = str(e)
            st.working = ""
            try:
                store(iid, st)   # the draft may already be adopted+deleted
            except Exception:
                pass
        finally:
            _STEP_LOCK.release()
            done.set()

    task = asyncio.create_task(job())
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)

    while not done.is_set():
        try:
            await asyncio.wait_for(asyncio.shield(done.wait()),
                                   timeout=TICK_SECONDS)
        except asyncio.TimeoutError:
            yield {"type": "tick", "elapsed": round(time.monotonic() - t0, 1)}
    elapsed = round(time.monotonic() - t0, 1)
    if box.get("error"):
        yield {"type": "error", "error": box["error"], "elapsed": elapsed}
    else:
        yield {"type": "result", "elapsed": elapsed,
               "generation_id": box["generation_id"],
               "project_id": box["project_id"],
               "definition": box["definition"],
               "state": box["state"], "labels": labels()}
