"""One GPU turn at a time (WB-039 R-8.4/R-9.2; npc_maker `services/gpu.py` port).

Every KoboldCPP generation and every ComfyUI drawing World Builder asks for
holds `turn()` — one lock per event loop, shared by every caller in the
process, so World Builder never puts two loads on the GPU at once. The
creator interview's step regime (`appcode/bff/creator.py` `_STEP_LOCK`)
joins this lock: a map draw waits behind an in-flight interview step and
vice versa. Re-entrant within one task. Other apps using the same GPU
aren't World Builder's to queue.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import weakref

_HOLDING = contextvars.ContextVar("world_builder_holding_gpu", default=False)
_LOCKS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()   # loop -> lock


def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _LOCKS.get(loop)
    if lock is None:
        lock = _LOCKS[loop] = asyncio.Lock()
    return lock


def busy() -> bool:
    """Someone in this process holds the GPU now (status line; never to decide)."""
    try:
        return _lock().locked()
    except RuntimeError:
        return False


@contextlib.asynccontextmanager
async def turn():
    if _HOLDING.get():
        yield
        return
    async with _lock():
        token = _HOLDING.set(True)
        try:
            yield
        finally:
            try:
                _HOLDING.reset(token)
            except ValueError:                  # closed from another context
                _HOLDING.set(False)
