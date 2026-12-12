"""A stand-in ComfyUI, for World Builder tests (WB-039 R-9.7; npc_maker's pattern).

    .venv/bin/python -m tests.fake_comfy_server 18082

Lists the files the map profile needs, takes a graph, and after `STATE.polls`
looks at its history answers with `batch_size` small PNGs, each a different
colour. `STATE` can make it fail, refuse, or hold a job until interrupted.
Never for anything but tests.
"""
from __future__ import annotations

import io
import os
import sys
import threading
import uuid
from dataclasses import dataclass, field

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image

INSTALLED = {
    "CheckpointLoaderSimple": ("ckpt_name", ["juggernautXL_ragnarokBy.safetensors"]),
    "LoraLoader": ("lora_name", ["sdxl_dnd_battlemap_lora.safetensors"]),
    "ControlNetLoader": ("control_net_name", ["control-canny-sdxl-fp16.safetensors"]),
    "UNETLoader": ("unet_name", ["flux-2-klein-4b.safetensors", "z_image_turbo_bf16.safetensors"]),
    "CLIPLoader": ("clip_name", ["qwen_3_4b.safetensors"]),
    "VAELoader": ("vae_name", ["ae.safetensors", "flux2-vae.safetensors"]),
}


@dataclass
class State:
    polls: int = 1                      # /history looks before a job is done
    fail: str = ""                      # an execution error's message, if set
    refuse: str = ""                    # /prompt answers 400 with this, if set
    hold: bool = False                  # jobs never finish until interrupted
    jobs: dict = field(default_factory=dict)     # prompt_id -> {graph, looks, state}
    graphs: list = field(default_factory=list)   # every graph queued, in order
    uploads: dict = field(default_factory=dict)  # uploaded name -> bytes length
    lock: threading.Lock = field(default_factory=threading.Lock)

    def reset(self):
        self.__init__()


STATE = State()
app = FastAPI()

# FAKE_COMFY_SIZE=448x576 when the picture should be inspected; tests keep 64x80.
SIZE = tuple(int(x) for x in os.environ.get("FAKE_COMFY_SIZE", "64x80").split("x"))


def _png(i: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", SIZE, (40 + 50 * i, 90, 160 - 30 * i)).save(buf, "PNG")
    return buf.getvalue()


def _batch(graph: dict) -> int:
    for node in graph.values():
        if "batch_size" in node.get("inputs", {}):
            return int(node["inputs"]["batch_size"])
    return 1


@app.get("/object_info/{loader}")
def object_info(loader: str):
    if loader not in INSTALLED:
        return JSONResponse({}, 200)
    name, files = INSTALLED[loader]
    return {loader: {"input": {"required": {name: [files]}}}}


@app.post("/prompt")
async def prompt(request: Request):
    body = await request.json()
    if STATE.refuse:
        return JSONResponse({"error": {"type": "prompt_outputs_failed_validation", "message": STATE.refuse}}, 400)
    pid = uuid.uuid4().hex
    with STATE.lock:
        STATE.jobs[pid] = {"graph": body["prompt"], "looks": 0, "state": "running"}
        STATE.graphs.append(body["prompt"])
    return {"prompt_id": pid, "number": len(STATE.graphs)}


@app.post("/upload/image")
async def upload_image(request: Request):
    form = await request.form()
    f = form.get("image")
    name = getattr(f, "filename", "upload.png") or "upload.png"
    data = await f.read()
    with STATE.lock:
        STATE.uploads[name] = len(data)
    return {"name": name, "subfolder": ""}


@app.get("/queue")
def queue():
    running = [[0, pid, {}, {}, []] for pid, j in STATE.jobs.items() if j["state"] == "running" and not j.get("lost")]
    return {"queue_running": running[:1], "queue_pending": running[1:]}


@app.get("/history/{pid}")
def history(pid: str):
    job = STATE.jobs.get(pid)
    if job is None or job.get("lost"):
        return {}
    job["looks"] += 1
    if job["state"] == "interrupted":
        return {pid: {"status": {"status_str": "error", "messages": [["execution_interrupted", {"prompt_id": pid}]]},
                      "outputs": {}}}
    if STATE.hold or job["looks"] < STATE.polls:
        return {}
    if STATE.fail:
        job["state"] = "failed"
        return {pid: {"status": {"status_str": "error", "messages": [
            ["execution_error", {"prompt_id": pid, "exception_message": STATE.fail}]]}, "outputs": {}}}
    job["state"] = "done"
    n = _batch(job["graph"])
    images = [{"filename": f"{pid}_{i}.png", "subfolder": "", "type": "output"} for i in range(n)]
    return {pid: {"status": {"status_str": "success", "completed": True, "messages": []},
                  "outputs": {"8": {"images": images}}}}


@app.get("/view")
def view(filename: str, subfolder: str = "", type: str = "output"):  # noqa: A002 - ComfyUI's name
    i = int(filename.rsplit("_", 1)[1].split(".")[0])
    return Response(_png(i), media_type="image/png")


@app.post("/interrupt")
async def interrupt(request: Request):
    body = await request.json()
    job = STATE.jobs.get(body.get("prompt_id"))
    if job and job["state"] == "running":
        job["state"] = "interrupted"
    return {}


@app.post("/queue")
async def queue_delete(request: Request):
    return {}


@app.post("/history")
async def history_delete(request: Request):
    for pid in (await request.json()).get("delete") or []:
        STATE.jobs.pop(pid, None)
    return {}


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18082
    STATE.polls = int(os.environ.get("FAKE_COMFY_POLLS", "1"))      # more: each drawing takes longer
    print(f"fake ComfyUI on http://127.0.0.1:{port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
