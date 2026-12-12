"""ComfyUI over HTTP for World Builder (WB-039 R-4/R-8; npc_maker `client.py` port).

List installed files, queue a graph, wait for its pictures, stop it. Async
(httpx), so a map job waits without holding a thread. It polls `/history` for
the result and `/queue` for where the job stands; progress is a nicety, the
picture is the point. Anything that can't reach ComfyUI raises
`ComfyUnreachable`; a graph ComfyUI refuses or fails, `ComfyError` with its
reason.

WB delta from npc_maker: the env name is `COMFYUI_BASE_URL` (R-9.5) and the
reachability default is the host-loopback bridge address.
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Callable, Optional

import httpx

DEFAULT_URL = "http://host.containers.internal:8188"
KINDS = {"checkpoints": ("CheckpointLoaderSimple", "ckpt_name"),
         "loras": ("LoraLoader", "lora_name"),
         "controlnet": ("ControlNetLoader", "control_net_name"),
         "diffusion_models": ("UNETLoader", "unet_name"),
         "text_encoders": ("CLIPLoader", "clip_name"),
         "vae": ("VAELoader", "vae_name")}
LOST_AFTER = 5                   # looks in a row that find the prompt nowhere
_DOWN = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError)


class ComfyError(RuntimeError):
    """ComfyUI answered, and the answer is no."""


class ComfyUnreachable(ComfyError):
    def __init__(self, detail: str = ""):
        super().__init__("ComfyUI can't be reached right now" + (f" ({detail})" if detail else ""))


class ComfyCancelled(ComfyError):
    def __init__(self):
        super().__init__("the drawing was stopped")


class NotInstalled(ComfyError):
    def __init__(self, name: str):
        super().__init__(f"{name} isn't installed in ComfyUI")
        self.name = name


def url() -> str:
    env = (os.environ.get("COMFYUI_BASE_URL") or os.environ.get("COMFYUI_URL"))
    return (env or DEFAULT_URL).rstrip("/")


class ComfyClient:
    def __init__(self, base_url: Optional[str] = None, timeout: float = 30.0, poll_s: float = 1.0,
                 transport: Optional[httpx.AsyncBaseTransport] = None):
        self.base = (base_url or url()).rstrip("/")
        self.transport = transport              # tests: an ASGI transport onto tests/fake_comfy_server.py
        self.timeout = timeout
        self.poll_s = poll_s
        self.client_id = uuid.uuid4().hex

    async def _call(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as http:
                r = await http.request(method, self.base + path, **kw)
        except _DOWN as exc:
            raise ComfyUnreachable(type(exc).__name__) from None
        if r.status_code >= 500:
            raise ComfyUnreachable(f"HTTP {r.status_code}")
        return r

    async def installed(self, kind: str) -> list[str]:
        """The file names ComfyUI lists for `kind` (one of KINDS)."""
        loader, field = KINDS[kind]
        r = await self._call("GET", f"/object_info/{loader}")
        try:
            r.raise_for_status()
            return list(r.json()[loader]["input"]["required"][field][0])
        except (httpx.HTTPStatusError, KeyError, IndexError, TypeError, ValueError):
            return []

    async def check(self, needs: dict) -> dict:
        """{kind: [names]} for the kinds in `needs` ({kind: file}); NotInstalled for the first file missing."""
        got = {kind: await self.installed(kind) for kind in dict.fromkeys(needs)}
        for kind, name in needs.items():
            if name not in got[kind]:
                raise NotInstalled(name)
        return got

    async def queue(self, graph: dict) -> str:
        r = await self._call("POST", "/prompt", json={"prompt": graph, "client_id": self.client_id})
        if r.status_code >= 400:
            try:
                err = r.json().get("error") or {}
                detail = err.get("message") or err.get("type") or r.text
            except ValueError:
                detail = r.text
            raise ComfyError(f"ComfyUI refused the drawing: {str(detail)[:200]}")
        return r.json()["prompt_id"]

    async def _state(self, prompt_id: str) -> str:
        r = await self._call("GET", "/queue")
        try:
            q = r.json()
        except ValueError:
            return ""
        if any(len(item) > 1 and item[1] == prompt_id for item in q.get("queue_running") or []):
            return "drawing"
        if any(len(item) > 1 and item[1] == prompt_id for item in q.get("queue_pending") or []):
            return "queued"
        return ""

    async def wait(self, prompt_id: str, on_progress: Optional[Callable[[str], None]] = None,
                   timeout_s: float = 600.0) -> list[bytes]:
        """The pictures `prompt_id` made, once it has finished. ComfyError if it failed, ComfyCancelled if
        it was stopped, TimeoutError past `timeout_s`."""
        deadline = time.monotonic() + timeout_s
        last, drew, missing = None, False, 0
        while time.monotonic() < deadline:
            r = await self._call("GET", f"/history/{prompt_id}")
            done = r.json().get(prompt_id) if r.status_code == 200 else None
            if done:
                return await self._pictures(done)
            state = await self._state(prompt_id)
            drew = drew or state == "drawing"
            # Neither queued, drawing nor finished, a few looks running: ComfyUI restarted or dropped it.
            missing = missing + 1 if not state else 0
            if missing >= LOST_AFTER:
                raise ComfyError("ComfyUI lost the drawing (was it restarted?)")
            if state != last and on_progress is not None and state:
                try:
                    on_progress(state)
                except Exception:  # noqa: BLE001 - a progress callback never fails the drawing
                    pass
            last = state
            await asyncio.sleep(self.poll_s)
        if not drew:
            raise TimeoutError(f"ComfyUI didn't start it within {int(timeout_s)} s; it may be busy with something else")
        raise TimeoutError(f"ComfyUI didn't finish within {int(timeout_s)} s")

    async def _pictures(self, done: dict) -> list[bytes]:
        status = done.get("status") or {}
        messages = [m for m in status.get("messages") or [] if isinstance(m, list) and m]
        if any(m[0] == "execution_interrupted" for m in messages):
            raise ComfyCancelled()
        if status.get("status_str") == "error":
            why = next((m[1].get("exception_message") for m in messages
                        if m[0] == "execution_error" and len(m) > 1 and isinstance(m[1], dict)), "") or "it failed"
            raise ComfyError(f"ComfyUI couldn't draw it: {str(why).strip()[:200]}")
        out, seen = [], set()
        for node in (done.get("outputs") or {}).values():
            for item in node.get("images") or []:
                if not isinstance(item, dict) or "filename" not in item:
                    continue
                ident = (item["filename"], item.get("subfolder", ""), item.get("type", "output"))
                if ident in seen or ident[2] != "output":
                    continue
                seen.add(ident)
                r = await self._call("GET", "/view", params={"filename": ident[0], "subfolder": ident[1],
                                                             "type": ident[2]})
                if r.status_code == 200:
                    out.append(r.content)
        if not out:
            raise ComfyError("ComfyUI finished without a picture")
        return out

    async def upload_image(self, data: bytes, name: str) -> str:
        """Upload `data` as `name` (overwrites); returns the LoadImage
        reference (subfolder-prefixed when ComfyUI answers one)."""
        r = await self._call("POST", "/upload/image",
                             files={"image": (name, data, "image/png")},
                             data={"overwrite": "true"})
        if r.status_code >= 400:
            raise ComfyError(f"image upload failed: HTTP {r.status_code}")
        try:
            info = r.json()
        except ValueError:
            raise ComfyError("image upload failed: unreadable response") from None
        sub = info.get("subfolder") or ""
        return (sub + "/" if sub else "") + (info.get("name") or name)

    async def interrupt(self, prompt_id: str) -> None:
        """Stop `prompt_id`: taken off the queue if it waits, interrupted if it is drawing (ComfyUI only
        interrupts the prompt named, never another app's). Best effort."""
        await self._call("POST", "/queue", json={"delete": [prompt_id]})
        if await self._state(prompt_id) == "drawing":
            await self._call("POST", "/interrupt", json={"prompt_id": prompt_id})

    async def forget(self, prompt_id: str) -> None:
        """Drop `prompt_id` from ComfyUI's history, once its pictures are kept here."""
        await self._call("POST", "/history", json={"delete": [prompt_id]})
