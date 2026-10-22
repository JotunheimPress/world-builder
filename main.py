"""
Rhapsode — FastAPI backend
Connects to KoboldCPP for text and image generation.
"""
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from contextlib import asynccontextmanager
from pathlib import Path
import json
import os
import re
from datetime import datetime

from models.schema import (
    Scenario, StorySession, GenerateRequest, ImageRequest,
    Message, StoryMode, KoboldSettings, ComfyUISettings, RPGStats, Character, Relationship
)
from services.kobold import KoboldClient
from services.comfyui import ComfyUIClient, STYLE_PRESETS, get_checkpoint_defaults
from services.prompt_builder import build_messages, build_image_prompt, active_npc_ids
from services import relationship as R
from services import emotions
from services import memory

from rhapsode.api import EngineDeps, build_router, delete_session_arcs
from rhapsode.store import Store

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
SESSIONS_DIR = DATA_DIR / "sessions"
SCENARIOS_DIR = DATA_DIR / "scenarios"
CHARACTERS_DIR = DATA_DIR / "characters"
RHAPSODE_DIR = DATA_DIR / "rhapsode"        # narrative-engine arc database

for d in (DATA_DIR, SESSIONS_DIR, SCENARIOS_DIR, CHARACTERS_DIR, RHAPSODE_DIR):
    d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# App state
# ---------------------------------------------------------------------------
sessions: dict[str, StorySession] = {}

_default_kobold_url = os.environ.get("KOBOLD_URL", "http://koboldcpp:5001")
kobold_settings = KoboldSettings(base_url=_default_kobold_url)
kobold_client = KoboldClient(kobold_settings.base_url)

_default_comfyui_url = os.environ.get("COMFYUI_URL", "http://comfyui:8188")
comfyui_settings = ComfyUISettings(base_url=_default_comfyui_url)
comfyui_client = ComfyUIClient(comfyui_settings.base_url)

# Narrative engine (rhapsode/). Arcs are session-scoped, like relationships.
arc_store = Store(os.environ.get("RHAPSODE_DB") or (RHAPSODE_DIR / "rhapsode.db"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    _ensure_default_scenario()
    yield
    await kobold_client.close()
    await comfyui_client.close()
    await engine_router.llm_holder.aclose()
    arc_store.close()


app = FastAPI(title="Rhapsode", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().isoformat()


async def _load_session(session_id: str) -> StorySession:
    if session_id in sessions:
        return sessions[session_id]
    path = SESSIONS_DIR / f"{session_id}.json"
    if not path.exists():
        raise HTTPException(404, f"Session '{session_id}' not found")
    sess = StorySession(**json.loads(path.read_text()))
    sessions[session_id] = sess
    return sess


async def _save_session(session: StorySession) -> None:
    session.updated_at = _now()
    sessions[session.id] = session
    (SESSIONS_DIR / f"{session.id}.json").write_text(session.model_dump_json(indent=2))


def _ensure_relationships(session: StorySession) -> None:
    """Lazily create a session-scoped relationship for each NPC (Phase 3 seeds these
    from a preset; for now they start neutral and evolve during the adventure)."""
    sc = session.scenario
    if not sc:
        return
    player = next((c for c in sc.characters if c.is_player), None)
    pid = player.id if player else ""
    for c in sc.characters:
        if not c.is_player and c.id not in session.relationships:
            if c.seed_relationship:                      # scenario-authored starting state
                session.relationships[c.id] = R.from_preset(c.seed_relationship, c.id, pid)
            else:
                session.relationships[c.id] = Relationship(character_id=c.id, persona_id=pid)


# ---------------------------------------------------------------------------
# Narrative engine routes
#
# The engine takes its dependencies by injection rather than importing this
# module, so rhapsode/ stays usable by a caller that has never heard of a
# StorySession. See rhapsode/api.py.
# ---------------------------------------------------------------------------
engine_router = build_router(EngineDeps(
    load_session=_load_session,
    save_session=_save_session,
    kobold_url=lambda: kobold_settings.base_url,
    store=arc_store,
))
app.include_router(engine_router)


def _ensure_default_scenario() -> None:
    default_path = SCENARIOS_DIR / "default-fantasy.json"
    if not default_path.exists():
        sc = Scenario(
            id="default-fantasy",
            name="The Wanderer's Tale",
            description="A classic fantasy adventure in the realm of Eldara.",
            tags=["fantasy", "adventure", "classic"],
            opening_scene=(
                "The crossroads at the edge of Thornwood Forest feel heavier than usual today. "
                "A weathered signpost points in four directions: to the north, the capital city of Valdris; "
                "east, the haunted Ashfen Moors; west, the merchant port of Cresthollow; "
                "south, the road you came from. Somewhere in the forest, a raven calls twice and falls silent."
            ),
        )
        sc.world.name = "Eldara"
        sc.world.description = "A medieval fantasy realm where magic is rare and dangerous, empires crumble, and old gods stir in their ancient tombs."
        sc.world.genre = "fantasy"
        sc.world.tone = "dark and adventurous"
        sc.world.time_period = "Medieval"
        sc.world.lore = "The Sundering War ended three centuries ago but its wounds still fester. Magic-users are mistrusted by common folk. The Iron Throne claims dominion but its reach grows thin at the borders."

        from models.schema import Character, NarratorConfig, GenerationConfig
        sc.characters = [
            Character(
                id="wanderer",
                name="The Wanderer",
                description="A scarred, grey-cloaked traveler with a hidden past and a reputation for solving problems others cannot.",
                personality="Stoic, pragmatic, secretly compassionate. Slow to trust but fiercely loyal once earned.",
                appearance="Weathered face, grey travelling cloak, a scar across the left eye, worn leather boots.",
                role="protagonist",
                speaking_style="Terse and measured. Rarely uses more words than necessary.",
                is_player=True,
            ),
            Character(
                id="lyria",
                name="Lyria",
                description="A young mage apprentice searching for her missing mentor in the ruins of the old magic colleges.",
                personality="Curious, impulsive, brave to the point of recklessness. Genuinely kind.",
                appearance="Red hair cropped short, ink-stained fingers, blue apprentice robes, a cracked crystal pendant.",
                role="supporting",
                speaking_style="Enthusiastic, asks many questions, occasionally slips in arcane terminology.",
                is_player=False,
            ),
        ]
        sc.narrator = NarratorConfig(
            persona="An omniscient storyteller in the tradition of classic dark fantasy novels",
            style="descriptive and cinematic",
            perspective="third",
            voice="Rich, evocative prose that dwells on atmosphere and sensory detail.",
        )
        sc.generation = GenerationConfig(
            max_tokens=400,
            temperature=0.82,
            top_p=0.92,
            top_k=40,
            rep_pen=1.1,
            paragraphs=3,
        )
        default_path.write_text(sc.model_dump_json(indent=2))


# ---------------------------------------------------------------------------
# Routes — frontend
# ---------------------------------------------------------------------------

@app.get("/")
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


# ---------------------------------------------------------------------------
# Routes — KoboldCPP
# ---------------------------------------------------------------------------

@app.get("/api/kobold/status")
async def kobold_status():
    return await kobold_client.check_status()


@app.get("/api/kobold/settings")
async def get_kobold_settings():
    return kobold_settings


@app.post("/api/kobold/settings")
async def update_kobold_settings(settings: KoboldSettings):
    global kobold_settings, kobold_client
    await kobold_client.close()
    kobold_settings = settings
    kobold_client = KoboldClient(settings.base_url)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Routes — ComfyUI
# ---------------------------------------------------------------------------

@app.get("/api/comfyui/status")
async def comfyui_status():
    return await comfyui_client.check_status()


@app.get("/api/comfyui/settings")
async def get_comfyui_settings():
    return comfyui_settings


@app.post("/api/comfyui/settings")
async def update_comfyui_settings(settings: ComfyUISettings):
    global comfyui_settings, comfyui_client
    await comfyui_client.close()
    comfyui_settings = settings
    comfyui_client = ComfyUIClient(settings.base_url)
    return {"ok": True}


@app.get("/api/comfyui/checkpoints")
async def list_checkpoints():
    try:
        return await comfyui_client.list_checkpoints()
    except Exception as e:
        raise HTTPException(502, f"Could not reach ComfyUI: {e}")


@app.get("/api/comfyui/samplers")
async def list_samplers():
    try:
        return await comfyui_client.list_samplers()
    except Exception as e:
        raise HTTPException(502, f"Could not reach ComfyUI: {e}")


@app.get("/api/comfyui/styles")
async def list_styles():
    return [{"id": k, "label": v["label"]} for k, v in STYLE_PRESETS.items()]


@app.get("/api/comfyui/checkpoint-defaults")
async def checkpoint_defaults(checkpoint: str = ""):
    return get_checkpoint_defaults(checkpoint)


# ---------------------------------------------------------------------------
# Routes — Sessions
# ---------------------------------------------------------------------------

@app.get("/api/sessions")
async def list_sessions():
    result = []
    for f in sorted(SESSIONS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(f.read_text())
            result.append({
                "id": data["id"],
                "name": data.get("name", "Unnamed"),
                "mode": data.get("mode", "story"),
                "created_at": data.get("created_at", ""),
                "updated_at": data.get("updated_at", ""),
            })
        except Exception:
            pass
    return result


@app.post("/api/sessions")
async def create_session(body: dict):
    sess = StorySession(**body)
    _ensure_relationships(sess)   # seed NPC relationships from scenario (session-scoped)
    await _save_session(sess)
    return sess


@app.get("/api/sessions/{session_id}/relationships")
async def get_session_relationships(session_id: str):
    """Per-NPC relationship summaries (stage + axes) for the UI strip."""
    sess = await _load_session(session_id)
    names = {c.id: c.name for c in (sess.scenario.characters if sess.scenario else [])}
    out = []
    for cid, rel in sess.relationships.items():
        s = R.summary(rel)
        s["character_id"] = cid
        s["name"] = names.get(cid, "?")
        out.append(s)
    return out


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    return await _load_session(session_id)


@app.put("/api/sessions/{session_id}")
async def update_session(session_id: str, body: dict):
    sess = await _load_session(session_id)
    allowed = {"name", "mode", "scenario", "rpg_stats"}
    for k, v in body.items():
        if k in allowed and hasattr(sess, k):
            setattr(sess, k, v)
    await _save_session(sess)
    return sess


@app.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str):
    sessions.pop(session_id, None)
    path = SESSIONS_DIR / f"{session_id}.json"
    if path.exists():
        path.unlink()
    # Arcs are session-scoped: they go with it.
    delete_session_arcs(arc_store, session_id)
    return {"ok": True}


@app.delete("/api/sessions/{session_id}/messages")
async def clear_messages(session_id: str):
    sess = await _load_session(session_id)
    sess.messages = []
    await _save_session(sess)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Routes — Scenarios
# ---------------------------------------------------------------------------

@app.get("/api/scenarios")
async def list_scenarios():
    result = []
    for f in SCENARIOS_DIR.glob("*.json"):
        try:
            data = json.loads(f.read_text())
            result.append({
                "id": data["id"],
                "name": data.get("name", "Unnamed"),
                "description": data.get("description", ""),
                "tags": data.get("tags", []),
            })
        except Exception:
            pass
    return result


@app.post("/api/scenarios")
async def create_scenario(scenario: Scenario):
    (SCENARIOS_DIR / f"{scenario.id}.json").write_text(scenario.model_dump_json(indent=2))
    return scenario


@app.get("/api/scenarios/{scenario_id}")
async def get_scenario(scenario_id: str):
    path = SCENARIOS_DIR / f"{scenario_id}.json"
    if not path.exists():
        raise HTTPException(404, "Scenario not found")
    return json.loads(path.read_text())


@app.put("/api/scenarios/{scenario_id}")
async def update_scenario(scenario_id: str, scenario: Scenario):
    scenario.id = scenario_id
    (SCENARIOS_DIR / f"{scenario_id}.json").write_text(scenario.model_dump_json(indent=2))
    return scenario


@app.delete("/api/scenarios/{scenario_id}")
async def delete_scenario(scenario_id: str):
    path = SCENARIOS_DIR / f"{scenario_id}.json"
    if path.exists():
        path.unlink()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Routes — Characters
# ---------------------------------------------------------------------------

@app.get("/api/characters")
async def list_characters():
    result = []
    for f in sorted(CHARACTERS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime):
        try:
            result.append(json.loads(f.read_text()))
        except Exception:
            pass
    return result


@app.post("/api/characters")
async def create_character(char: Character):
    (CHARACTERS_DIR / f"{char.id}.json").write_text(char.model_dump_json(indent=2))
    return char


@app.get("/api/characters/{char_id}")
async def get_character(char_id: str):
    path = CHARACTERS_DIR / f"{char_id}.json"
    if not path.exists():
        raise HTTPException(404, "Character not found")
    return json.loads(path.read_text())


@app.put("/api/characters/{char_id}")
async def update_character(char_id: str, char: Character):
    char.id = char_id
    (CHARACTERS_DIR / f"{char_id}.json").write_text(char.model_dump_json(indent=2))
    return char


@app.delete("/api/characters/{char_id}")
async def delete_character(char_id: str):
    path = CHARACTERS_DIR / f"{char_id}.json"
    if path.exists():
        path.unlink()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Routes — Generation
# ---------------------------------------------------------------------------

@app.post("/api/generate")
async def generate(req: GenerateRequest):
    sess = await _load_session(req.session_id)

    # Add player input as a message before generating
    if req.input_text.strip():
        player_msg = Message(role="player", content=req.input_text.strip())
        sess.messages.append(player_msg)

    _ensure_relationships(sess)   # session-scoped relationships for NPCs (Phase 2)
    messages = build_messages(sess, req.input_text.strip(), req.action_type)

    sc = sess.scenario
    gen = sc.generation if sc else None

    # Token budget scales with requested paragraph count so responses always
    # complete naturally. ~400 tokens per paragraph + 200 overhead is generous
    # enough for rich prose; the continuation loop in kobold.py handles any overflow.
    _paragraphs = gen.paragraphs if gen else 2
    if sess.mode == StoryMode.CHAT:
        _paragraphs = min(_paragraphs, 2)
    _max_tokens = _paragraphs * 400 + 200

    params: dict = {
        "max_tokens": _max_tokens,
        "temperature": gen.temperature if gen else kobold_settings.temperature,
        "top_p": gen.top_p if gen else kobold_settings.top_p,
        # KoboldCPP-specific extensions honoured even via the OpenAI-compatible endpoint
        "top_k": gen.top_k if gen else kobold_settings.top_k,
        "rep_pen": gen.rep_pen if gen else kobold_settings.rep_pen,
        "rep_pen_range": kobold_settings.rep_pen_range,
    }

    # Stop sequences: only natural ones (prevent model writing the player's lines)
    stop_seqs = list(gen.stop_sequences) if gen and gen.stop_sequences else []
    if sc:
        player = next((c for c in sc.characters if c.is_player), None)
        if player:
            for pat in (f"\n{player.name}:", f"{player.name}:"):
                if pat not in stop_seqs:
                    stop_seqs.append(pat)
    if stop_seqs:
        params["stop"] = stop_seqs

    # Determine narrator role label for chat mode
    if sess.mode == StoryMode.CHAT and sc:
        chat_char = next((c for c in sc.characters if not c.is_player), None)
        narrator_role = f"character:{chat_char.name}" if chat_char else "narrator"
    else:
        narrator_role = "narrator"

    async def stream_response():
        full_text = ""
        try:
            async for token in kobold_client.chat_generate_stream(messages, params):
                full_text += token
                yield f"data: {json.dumps({'token': token})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
            return

        text = full_text.strip()
        if not text:
            yield f"data: {json.dumps({'error': 'No text generated'})}\n\n"
            return

        # Parse RPG stat changes if in RPG mode
        rpg_deltas: dict = {}
        if sess.mode == StoryMode.RPG and sess.rpg_stats:
            rpg_deltas = _parse_rpg_deltas(text)
            if rpg_deltas:
                _apply_rpg_deltas(sess.rpg_stats, rpg_deltas)

        # Evolve session-scoped relationships from this turn's emotional read.
        rel_summ: dict = {}
        if sess.scenario and sess.relationships:
            try:
                emo = await emotions.classify(kobold_client, text, labels=emotions.FULL_EMOTIONS)
                for cid in active_npc_ids(sess, sess.scenario, text):
                    rel = sess.relationships.get(cid)
                    if not rel:
                        continue
                    power = rel.power_dynamic if rel.power_dynamic is not None else 0.0
                    social = rel.social_acceptance if rel.social_acceptance is not None else 50.0
                    R.update(rel, emo, power, social)
                    rel_summ[cid] = R.summary(rel)
            except Exception:
                rel_summ = {}

        ai_msg = Message(role=narrator_role, content=text)
        sess.messages.append(ai_msg)
        try:
            await memory.summarize(kobold_client, sess)   # fold older turns as history grows
        except Exception:
            pass
        await _save_session(sess)

        done_payload: dict = {"done": True, "message_id": ai_msg.id}
        if rpg_deltas:
            done_payload["rpg_deltas"] = rpg_deltas
            done_payload["rpg_stats"] = sess.rpg_stats.model_dump()
        if rel_summ:
            done_payload["relationships"] = rel_summ
        yield f"data: {json.dumps(done_payload)}\n\n"

    return StreamingResponse(
        stream_response(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/generate/image")
async def generate_image(req: ImageRequest):
    # Merge request fields with saved settings (request overrides settings)
    checkpoint = req.checkpoint or comfyui_settings.checkpoint
    if not checkpoint:
        # Auto-pick first available checkpoint
        try:
            available = await comfyui_client.list_checkpoints()
            if not available:
                raise HTTPException(500, "No checkpoints found in ComfyUI")
            checkpoint = available[0]
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"Cannot reach ComfyUI: {e}")

    try:
        image_b64 = await comfyui_client.generate(
            positive=req.prompt,
            negative=req.negative_prompt or comfyui_settings.negative_prompt,
            checkpoint=checkpoint,
            style=req.style or comfyui_settings.style,
            width=req.width or comfyui_settings.width,
            height=req.height or comfyui_settings.height,
            steps=req.steps or comfyui_settings.steps,
            cfg=req.cfg_scale or comfyui_settings.cfg_scale,
            sampler=req.sampler or comfyui_settings.sampler,
            scheduler=req.scheduler or comfyui_settings.scheduler,
            seed=req.seed,
        )
    except TimeoutError as e:
        raise HTTPException(504, str(e))
    except Exception as e:
        raise HTTPException(500, f"ComfyUI generation failed: {e}")

    # Attach image to a specific message, or the last message if only session_id given
    if req.session_id:
        try:
            sess = await _load_session(req.session_id)
            if req.target_message_id:
                msg = next((m for m in sess.messages if m.id == req.target_message_id), None)
                if msg:
                    msg.image = image_b64
                    await _save_session(sess)
            elif sess.messages:
                sess.messages[-1].image = image_b64
                await _save_session(sess)
        except Exception:
            pass

    return {"image": image_b64, "checkpoint": checkpoint}


@app.delete("/api/sessions/{session_id}/messages/{message_id}/image")
async def delete_message_image(session_id: str, message_id: str):
    sess = await _load_session(session_id)
    msg = next((m for m in sess.messages if m.id == message_id), None)
    if not msg:
        raise HTTPException(404, "Message not found")
    msg.image = None
    await _save_session(sess)
    return {"ok": True}


# ---------------------------------------------------------------------------
# RPG stat delta helpers
# ---------------------------------------------------------------------------

_DELTA_RE = re.compile(
    r'\[(HP|GOLD|XP|EXP|GAINED|LOST|SKILL|QUEST):\s*([^\]]+)\]',
    re.IGNORECASE,
)


def _parse_rpg_deltas(text: str) -> dict:
    deltas: dict = {}
    for m in _DELTA_RE.finditer(text):
        key = m.group(1).upper()
        val = m.group(2).strip()
        deltas[key] = val
    return deltas


def _apply_rpg_deltas(stats: RPGStats, deltas: dict) -> None:
    for key, val in deltas.items():
        try:
            if key == "HP":
                n = int(val)
                stats.hp = max(0, min(stats.max_hp, stats.hp + n))
            elif key == "GOLD":
                n = int(val)
                stats.gold = max(0, stats.gold + n)
            elif key in ("XP", "EXP"):
                n = int(val)
                stats.experience += n
                if stats.experience >= stats.level * 100:
                    stats.experience -= stats.level * 100
                    stats.level += 1
            elif key == "GAINED":
                if val not in stats.inventory:
                    stats.inventory.append(val)
            elif key == "LOST":
                stats.inventory = [i for i in stats.inventory if i.lower() != val.lower()]
            elif key == "SKILL":
                if val not in stats.skills:
                    stats.skills.append(val)
            elif key == "QUEST":
                if val not in stats.quests:
                    stats.quests.append(val)
        except (ValueError, TypeError):
            pass
