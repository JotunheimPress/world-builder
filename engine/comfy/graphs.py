"""ComfyUI graphs for the map job (WB-039 R-4; npc_maker `graphs.py` port).

Ported from npc_maker's builders (themselves from Iguana Studio's MIT
`text2img.py`/`zimage.py`/`flux2.py`), cut to what a battlemap needs:
text to image, no LoRAs, no img2img, one image per run. Node ids and wiring
are kept as there, so a test can compare the two on the same input.

  sdxl    CheckpointLoaderSimple, CLIPTextEncodeSDXL both ways, KSampler, the profile's negative
  sd15    CheckpointLoaderSimple, CLIPTextEncode both ways, EmptyLatentImage, KSampler — for
          SD1.5-class checkpoints (AbsoluteReality etc.), which CLIPTextEncodeSDXL refuses
  zimage  UNETLoader + CLIPLoader(lumina2, qwen_3_4b) + VAELoader(ae), ModelSamplingAuraFlow shift 3,
          EmptySD3LatentImage, KSampler; CFG 1 never reads a negative, so it is sent empty
  flux2   UNETLoader + CLIPLoader(flux2) + VAELoader, CFGGuider with a zeroed negative (Klein distilled)
          or the negative's text (Klein base), RandomNoise, KSamplerSelect, Flux2Scheduler,
          SamplerCustomAdvanced, EmptyFlux2LatentImage
"""
from __future__ import annotations

import os

ZIMAGE_TEXT_ENCODER = "qwen_3_4b.safetensors"
ZIMAGE_VAE = "ae.safetensors"
ZIMAGE_SHIFT = 3.0
FLUX2_TEXT_ENCODERS = {"9b": ("qwen_3_8b_fp8mixed.safetensors", "qwen_3_8b.safetensors",
                              "qwen_3_8b_fp4mixed.safetensors"),
                       "4b": ("qwen_3_4b.safetensors", "qwen_3_4b_fp4_flux2.safetensors")}
FLUX2_VAES = ("flux2-vae.safetensors", "full_encoder_small_decoder.safetensors")
PREFIX = "world_builder_map"

# The kinds of model file ComfyUI lists (client.KINDS), and which kind each family's model is.
LOADER = {"sdxl": "checkpoints", "sd15": "checkpoints",
          "zimage": "diffusion_models", "flux2": "diffusion_models"}
TEXT_ENCODERS = "text_encoders"
VAES = "vae"

_NEGATIVE = ("blurry, low quality, watermark, text, cartoon, "
             "perspective view, interior view, first-person view, walls, "
             "ceiling, room interior, isometric, photorealistic, people")


def map_profile() -> dict:
    """The map job's draw profile, from env (R-4.1: env-configured backend).
    Every field can be overridden so the host's installed checkpoints decide;
    `check()` pre-flights whatever is set (R-8.1)."""
    return {
        "family": os.environ.get("WB_MAP_FAMILY", "sdxl"),
        "checkpoint": os.environ.get("WB_MAP_CHECKPOINT",
                                     "juggernautXL_ragnarokBy.safetensors"),
        "negative": os.environ.get("WB_MAP_NEGATIVE", _NEGATIVE),
        "width": int(os.environ.get("WB_MAP_WIDTH", "1024")),
        "height": int(os.environ.get("WB_MAP_HEIGHT", "1024")),
        "steps": int(os.environ.get("WB_MAP_STEPS", "30")),
        "cfg": float(os.environ.get("WB_MAP_CFG", "7.0")),
        "sampler": os.environ.get("WB_MAP_SAMPLER", "dpmpp_2m"),
        "scheduler": os.environ.get("WB_MAP_SCHEDULER", "karras"),
        "lora": os.environ.get("WB_MAP_LORA", ""),
        "lora_strength": float(os.environ.get("WB_MAP_LORA_STRENGTH", "1.0")),
        "controlnet": os.environ.get("WB_MAP_CONTROLNET", ""),
        "control_strength": float(os.environ.get("WB_MAP_CONTROL_STRENGTH",
                                                 "0.75")),
        "control_source": os.environ.get("WB_MAP_CONTROL_SOURCE", "drawio"),
        "labels": os.environ.get("WB_MAP_LABELS", "numbers"),
    }


class GraphError(ValueError):
    pass


def _flux2_size(checkpoint: str) -> str:
    return "9b" if "9b" in checkpoint.lower() else "4b"


def flux2_distilled(checkpoint: str) -> bool:
    return "base" not in checkpoint.lower()


def pick(prefs, installed) -> str:
    """The first of `prefs` ComfyUI has; with no list known, the first."""
    for name in prefs:
        if installed is None or name in installed:
            return name
    return prefs[0]


def needs(profile: dict, installed: dict | None = None) -> dict:
    """{kind: file} every file this profile's graph loads, for checking before
    queueing. `installed` is {kind: [names]} as far as known, to pick FLUX.2's
    text encoder and VAE."""
    family, ckpt = profile["family"], profile["checkpoint"]
    if family not in LOADER:
        raise GraphError(f"model.family: {family!r} isn't one World Builder draws with")
    out = {LOADER[family]: ckpt}
    if profile.get("lora"):
        out["loras"] = profile["lora"]
    if profile.get("controlnet"):
        out["controlnet"] = profile["controlnet"]
    if family == "zimage":
        out[TEXT_ENCODERS], out[VAES] = ZIMAGE_TEXT_ENCODER, ZIMAGE_VAE
    elif family == "flux2":
        got = installed or {}
        out[TEXT_ENCODERS] = pick(FLUX2_TEXT_ENCODERS[_flux2_size(ckpt)], got.get(TEXT_ENCODERS))
        out[VAES] = pick(FLUX2_VAES, got.get(VAES))
    return out


def build(profile: dict, positive: str, negative: str, seed: int, batch: int = 1,
          installed: dict | None = None) -> dict:
    """The API-format graph drawing `batch` images of `positive` with `profile`."""
    if not 1 <= batch <= 4:
        raise GraphError("batch: 1–4")
    if not 0 <= seed < 2 ** 32:
        raise GraphError("seed: 0 to 2³²−1")
    family = profile["family"]
    w = int(profile["width"])
    h = int(profile["height"])
    steps = int(profile["steps"])
    cfg = float(profile["cfg"])
    files = needs(profile, installed)
    if family in ("sdxl", "sd15"):
        if family == "sd15":
            def enc(text):
                return {"class_type": "CLIPTextEncode",
                        "inputs": {"text": text, "clip": ["1", 1]}}
        else:
            def enc(text):
                return {"class_type": "CLIPTextEncodeSDXL",
                        "inputs": {"width": w, "height": h, "crop_w": 0,
                                   "crop_h": 0, "target_width": w,
                                   "target_height": h, "text_g": text,
                                   "text_l": text, "clip": ["1", 1]}}
        graph = {
            "1": {"class_type": "CheckpointLoaderSimple",
                  "inputs": {"ckpt_name": files["checkpoints"]}},
            "2": enc(positive),
            "3": enc(negative),
            "4": {"class_type": "EmptyLatentImage",
                  "inputs": {"width": w, "height": h, "batch_size": batch}},
            "5": {"class_type": "KSampler",
                  "inputs": {"seed": seed, "steps": steps, "cfg": cfg,
                             "sampler_name": profile["sampler"],
                             "scheduler": profile["scheduler"], "denoise": 1.0,
                             "model": ["1", 0],
                             "positive": ["2", 0], "negative": ["3", 0],
                             "latent_image": ["4", 0]}},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": PREFIX, "images": ["6", 0]}},
        }
        if profile.get("lora"):
            graph = _with_lora(graph, profile["lora"],
                               profile["lora_strength"])
        return graph
    return _non_sdxl(family, profile, files, positive, negative, seed,
                     w, h, steps, cfg)


def build_img2img(profile: dict, positive: str, negative: str, seed: int,
                  image_ref: str, denoise: float,
                  installed: dict | None = None) -> dict:
    """img2img (WB-044 phase 0): keep the control image's composition and
    re-texture it at `denoise`. The image encodes through the checkpoint's
    own VAE; the sampler starts from that latent."""
    base = build(profile, positive, negative, seed, 1, installed)
    base["9"] = {"class_type": "LoadImage",
                 "inputs": {"image": image_ref, "upload": "image"}}
    base["9e"] = {"class_type": "VAEEncode",
                  "inputs": {"pixels": ["9", 0], "vae": ["1", 2]}}
    base["5"]["inputs"]["latent_image"] = ["9e", 0]
    base["5"]["inputs"]["denoise"] = denoise
    return base


def _with_lora(graph: dict, lora_name: str, strength: float) -> dict:
    """Insert a LoraLoader between the checkpoint's MODEL/CLIP outputs and
    their consumers (WB_MAP_LORA, WB-039). Node id `1l`; the KSampler reads
    the LoRA's MODEL output, both text encoders its CLIP output."""
    g = {k: dict(v, inputs=dict(v["inputs"])) for k, v in graph.items()}
    g["1l"] = {"class_type": "LoraLoader",
               "inputs": {"lora_name": lora_name,
                          "strength_model": strength,
                          "strength_clip": strength,
                          "model": list(g["5"]["inputs"]["model"]),
                          "clip": list(g["2"]["inputs"]["clip"])}}
    g["5"]["inputs"]["model"] = ["1l", 0]
    for node in ("2", "3"):
        clip = g[node]["inputs"].get("clip")
        if isinstance(clip, list) and clip[0] == "1":
            g[node]["inputs"]["clip"] = ["1l", 1]
    return g


def build_control(profile: dict, positive: str, negative: str, seed: int,
                  control_image: str, installed: dict | None = None) -> dict:
    """The ControlNet variant (WB-039 R-10): the control image — the
    project's drawio plan PNG, already uploaded — carries the layout, so
    the sampler's conditioning flows through ControlNetApply. `profile`
    must carry a non-empty `controlnet` (pre-flight checks the file)."""
    if not profile.get("controlnet"):
        raise GraphError("build_control: profile has no controlnet")
    base = build(profile, positive, negative, seed, 1, installed)
    base["9"] = {"class_type": "LoadImage",
                 "inputs": {"image": control_image, "upload": "image"}}
    base["9c"] = {"class_type": "ControlNetLoader",
                  "inputs": {"control_net_name": profile["controlnet"]}}
    base["ca"] = {"class_type": "ControlNetApplyAdvanced",
                  "inputs": {"positive": base["5"]["inputs"]["positive"],
                             "negative": base["5"]["inputs"]["negative"],
                             "control_net": ["9c", 0],
                             "image": ["9", 0],
                             "strength": profile["control_strength"],
                             "start_percent": 0.0,
                             "end_percent": 1.0}}
    base["5"]["inputs"]["positive"] = ["ca", 0]
    base["5"]["inputs"]["negative"] = ["ca", 1]
    return base


def _non_sdxl(family, profile, files, positive, negative, seed, w, h, steps, cfg):
    """The UNETLoader families (zimage, flux2) — node ids kept from npc_maker."""
    loaders = {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": profile["checkpoint"], "weight_dtype": "default"}},
        "1c": {"class_type": "CLIPLoader",
               "inputs": {"clip_name": files[TEXT_ENCODERS],
                          "type": "lumina2" if family == "zimage" else "flux2",
                          "device": "default"}},
        "1v": {"class_type": "VAELoader", "inputs": {"vae_name": files[VAES]}},
    }
    if family == "zimage":
        return {
            **loaders,
            "1s": {"class_type": "ModelSamplingAuraFlow",
                   "inputs": {"model": ["1", 0], "shift": ZIMAGE_SHIFT}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": positive, "clip": ["1c", 0]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative or "", "clip": ["1c", 0]}},
            "4": {"class_type": "EmptySD3LatentImage",
                  "inputs": {"width": w, "height": h, "batch_size": 1}},
            "6": {"class_type": "KSampler",
                  "inputs": {"seed": seed, "steps": steps, "cfg": cfg,
                             "sampler_name": profile["sampler"],
                             "scheduler": profile["scheduler"], "denoise": 1.0,
                             "model": ["1s", 0],
                             "positive": ["2", 0], "negative": ["3", 0],
                             "latent_image": ["4", 0]}},
            "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1v", 0]}},
            "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": PREFIX, "images": ["7", 0]}},
        }
    if family == "flux2":
        neg = ({"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["2", 0]}}
               if flux2_distilled(profile["checkpoint"]) else
               {"class_type": "CLIPTextEncode", "inputs": {"text": negative or "", "clip": ["1c", 0]}})
        return {
            **loaders,
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": positive, "clip": ["1c", 0]}},
            "3": neg,
            "g": {"class_type": "CFGGuider",
                  "inputs": {"model": ["1", 0], "positive": ["2", 0],
                             "negative": ["3", 0], "cfg": cfg}},
            "4": {"class_type": "EmptyFlux2LatentImage",
                  "inputs": {"width": w, "height": h, "batch_size": 1}},
            "s": {"class_type": "Flux2Scheduler", "inputs": {"steps": steps, "width": w, "height": h}},
            "n": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
            "k": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": profile["sampler"]}},
            "6": {"class_type": "SamplerCustomAdvanced",
                  "inputs": {"noise": ["n", 0], "guider": ["g", 0], "sampler": ["k", 0],
                             "sigmas": ["s", 0], "latent_image": ["4", 0]}},
            "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1v", 0]}},
            "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": PREFIX, "images": ["7", 0]}},
        }
    raise GraphError(f"model.family: {family!r} isn't one World Builder draws with")
