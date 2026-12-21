"""WB-040 — the guided scene interview engine (spec R-1/R-3/R-5/R-6).

The AI asks about one scene aspect at a time (suggested answers included),
a second call records what the user's answer settles, and code validates
every value against its aspect's shape before keeping it — the model never
writes the draft directly. Provenance is total: open / yours / ai / source
/ skipped (npc_maker's pattern, READ_THEN_ASK rule).

The engine is sync and testable offline: every model step goes through
``engine.llm.complete``, which the offline tests replace with a fake. The
interview stops at the compiled prompt + draft intent + definition file —
it never generates a scene itself (design D-10).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Optional

from models.interview import (
    Aspect,
    AspectState,
    Interview,
    InterviewSource,
    InterviewTurn,
)
from models.intent import STYLE_MAX, IntentItem, IntentOutput
from engine import creator_grammar
from engine.llm import DEFAULT_BASE_URL, Generation, complete

import userdata

ASK_TOKENS = 900        # live-measured 2026-12-06: title-grounded, three-verbose-option questions outran npc_maker's 600 (truncated = unparseable)
RECORD_TOKENS = 800
MAX_TURNS_SHOWN = 12    # recent turns in a prompt; the draft is the memory
ASK_VERSION = "wb040-ask-1"
RECORD_VERSION = "wb040-record-1"
GENERATE_NOW = "Generate now"
GO_DEEPER = "Go deeper"


class CreatorError(ValueError):
    """A request that doesn't make sense, or a step that failed; the
    message is for the user (spec R-8.2)."""


# ---------------------------------------------------------------------------
# R-1 — the scene kind: data, not code
# ---------------------------------------------------------------------------
SCENE_KIND: list[Aspect] = [
    Aspect(key="purpose", label="Purpose",
           hint="what happens here; what the room is for"),
    Aspect(key="size", label="Size",
           hint="rough dimensions and shape"),
    Aspect(key="mood", label="Mood",
           hint="the feeling walking in"),
    Aspect(key="light", label="Light",
           hint="light sources and time of day"),
    Aspect(key="objects", label="Objects",
           hint="notable furnishings, each a short phrase", shape="list"),
    Aspect(key="occupants", label="Occupants",
           hint="who or what is here, doing what", required=False, shape="list"),
    Aspect(key="exits", label="Exits",
           hint="doors and connections", required=False, shape="list"),
    Aspect(key="materials", label="Materials",
           hint="era, materials, state of repair", required=False),
]
ASPECTS: dict[str, Aspect] = {a.key: a for a in SCENE_KIND}


def new_interview(title: str = "") -> Interview:
    """A fresh interview: every aspect open, nothing asked yet."""
    return Interview(
        title=title,
        aspects={a.key: AspectState() for a in SCENE_KIND},
    )


def _aspect_state(state: Interview, key: str) -> AspectState:
    st = state.aspects.get(key)
    if st is None:
        raise CreatorError(f"the interview has no aspect {key!r}")
    return st


def next_aspect(state: Interview) -> Optional[Aspect]:
    """The next aspect to ask about: required first, in kind order; the
    optional ones only once the user went deeper (spec R-3.6)."""
    for a in SCENE_KIND:
        if a.required and state.aspects[a.key].status == "open":
            return a
    if state.deeper:
        for a in SCENE_KIND:
            if not a.required and state.aspects[a.key].status == "open":
                return a
    return None


def _draft_lines(state: Interview) -> list[str]:
    """The settled draft, one line per aspect, for the prompts."""
    lines = []
    for a in SCENE_KIND:
        st = state.aspects.get(a.key)
        if st is None or st.status == "open" or st.value in (None, "", []):
            continue
        values = st.value if isinstance(st.value, list) else [st.value]
        lines.append(f"{a.label.lower()} ({st.status}): "
                     + "; ".join(str(v) for v in values))
    return lines


# ---------------------------------------------------------------------------
# R-3.1/R-3.2 — the two prompts
# ---------------------------------------------------------------------------
ASK_RULES = (
    "You run one step of an interview that plans a single room for a 3D\n"
    "scene builder. Reply with ONE JSON object and nothing else:\n"
    '{"question": string, "options": [string, string, string] or\n'
    ' [string, string]}\n'
    "- Ask about ONE thing: the aspect named below.\n"
    "- options: 2-3 CONCRETE suggested answers for it, grounded in what is\n"
    "  already settled. Keep each under 200 characters.\n"
    "- Valid JSON only; no markdown; no comments; no text outside the JSON."
)

RECORD_RULES = (
    "You record one answer in an interview that plans a single room for a\n"
    "3D scene builder. Reply with ONE JSON object and nothing else:\n"
    '{"set": {aspect_key: value, ...}}\n'
    "Keys must be from: purpose, size, mood, light, objects, occupants,\n"
    "exits, materials. A text aspect's value is one string (max 600\n"
    "chars); a list aspect's value is an array of short phrases (max 8,\n"
    "each max 600 chars).\n"
    "- Set ONLY the asked aspect, from the user's answer.\n"
    "- Do not set any other aspect, even if the answer seems to touch\n"
    "  it — other aspects get their own questions.\n"
    "- Valid JSON only; no markdown; no comments."
)

RECORD_DECIDE_RULES = (
    "You propose a value in an interview that plans a single room for a\n"
    "3D scene builder. Reply with ONE JSON object and nothing else:\n"
    '{"set": {aspect_key: value}}\n'
    "Keys must be from: purpose, size, mood, light, objects, occupants,\n"
    "exits, materials. A text aspect's value is one string (max 600\n"
    "chars); a list aspect's value is an array of short phrases (max 8,\n"
    "each max 600 chars).\n"
    "- Propose ONE concrete, usable value for the asked aspect, fitting\n"
    "  what is already settled.\n"
    "- Valid JSON only; no markdown; no comments."
)


def build_ask_prompt(state: Interview, aspect: Aspect) -> str:
    settled = "\n".join(_draft_lines(state)) or "(nothing settled yet)"
    history = "\n".join(_transcript_lines(state)) or "(the interview just started)"
    return (
        f"{ASK_RULES}\n\n"
        f"Settled so far:\n{settled}\n\n"
        f"Conversation so far:\n{history}\n\n"
        f"The scene being planned: {state.title.strip() or '(not named yet)'}.\n\n"
        f"Ask the question about {aspect.label} now ({aspect.hint}).\n"
        f"Suggestions must fit that kind of scene."
    )


def build_record_prompt(state: Interview, aspect: Aspect, text: str,
                        *, decide: bool = False, error: str = "") -> str:
    rules = RECORD_DECIDE_RULES if decide else RECORD_RULES
    settled = "\n".join(_draft_lines(state)) or "(nothing settled yet)"
    user = (
        f"{rules}\n\n"
        f"Settled so far:\n{settled}\n\n"
        f"The asked aspect: {aspect.label} ({aspect.hint}).\n"
    )
    if decide:
        user += "\nDecide a good value for it now.\n"
    else:
        user += f"\nThe user's answer:\n{text}\n"
    if error:
        user += (f"\nYour previous reply was rejected: {error}\n"
                 "Reply again, fixed.\n")
    return user


# ---------------------------------------------------------------------------
# R-3.3/R-3.4 — parse + validate the record call's reply
# ---------------------------------------------------------------------------
def parse_json(answer: str) -> Optional[dict]:
    """The first JSON object in the answer, or None (npc_maker's parser)."""
    text = (answer or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                esc = (ch == "\\") and not esc
                if ch == '"' and not esc:
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        out = json.loads(text[start:i + 1])
                    except ValueError:
                        break
                    return out if isinstance(out, dict) else None
        start = text.find("{", start + 1)
    return None


def _validate_value(aspect: Aspect, value: Any) -> Any:
    """One value against its aspect's shape (spec R-3.4). Raises ValueError."""
    if aspect.shape == "text":
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{aspect.key} must be a non-empty string")
        return value.strip()[:aspect.max_chars]
    if not isinstance(value, list) or not value:
        raise ValueError(f"{aspect.key} must be a non-empty array of phrases")
    out = []
    for item in value[:aspect.max_items]:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{aspect.key} items must be non-empty strings")
        out.append(item.strip()[:aspect.max_chars])
    return out


def validated_set(doc: Any, asked: Optional[str] = None,
                  *, lenient_side: bool = False) -> dict[str, Any]:
    """The record call's `set` object, every value checked (R-3.4). Raises
    ValueError with a short reason for the retry round. `asked` is None for
    digest calls (no single asked aspect — any non-empty set is fine).

    `lenient_side` (the record call's live behavior, 2026-12-06): the ASKED
    aspect validates strictly — its failure retries, then errors — but an
    invalid SIDE field is dropped, not fatal: the model overreaching on a
    side guess must not kill the user's answer."""
    """The record call's `set` object, every value checked (R-3.4). Raises
    ValueError with a short reason for the retry round."""
    if not isinstance(doc, dict) or not isinstance(doc.get("set"), dict):
        raise ValueError('reply must be {"set": {...}}')
    members = doc["set"]
    if not members:
        raise ValueError('"set" is empty')
    if asked is not None and asked not in members:
        raise ValueError(f'"set" must include the asked aspect "{asked}"')
    out: dict[str, Any] = {}
    for key, value in members.items():
        aspect = ASPECTS.get(key)
        if aspect is None:
            raise ValueError(f'unknown aspect key "{key}"')
        try:
            out[key] = _validate_value(aspect, value)
        except ValueError:
            if lenient_side and key != asked:
                continue          # dropped: the model overreached a side field
            raise
    return out


def _log_call(state: Interview, gen: Generation) -> None:
    """One summary line per model call (spec R-8.1) — the state file stays
    small; the backend log carries the full prompts."""
    state.calls.append({
        "stage": gen.stage,
        "prompt_version": gen.prompt_version,
        "attempt": gen.attempt,
        "seed": gen.seed,
        "latency_ms": gen.latency_ms,
        "grammar_hash": gen.grammar_hash,
        "truncated": gen.truncated,
        "prompt_chars": len(gen.prompt),
        "reply_chars": len(gen.text),
    })


def _record_call(state: Interview, aspect: Aspect, text: str, *, decide: bool,
                 base_url: str = DEFAULT_BASE_URL,
                 seed: Optional[int] = None) -> dict[str, Any]:
    """One record call with its single retry round (spec R-3.4, R-8).
    Call records are appended only when the reply finally validates — a
    failed step leaves the interview state byte-identical (R-3.8)."""
    grammar = creator_grammar.get_record_grammar()
    error = ""
    gens: list[Generation] = []
    for attempt in (0, 1):
        prompt = build_record_prompt(state, aspect, text, decide=decide,
                                     error=error)
        gen = complete(prompt, base_url=base_url, max_length=RECORD_TOKENS,
                       grammar=grammar, stage="record",
                       prompt_version=RECORD_VERSION, attempt=attempt,
                       seed=seed)
        gens.append(gen)
        try:
            settled = validated_set(parse_json(gen.text), aspect.key,
                                    lenient_side=True)
            # R-3.4b (live e2e 2026-12-06): the record call settles ONLY the
            # asked aspect — the model invented whole aspects from a terse
            # answer when allowed side fields. Multi-fill stays where it is
            # grounded: the source digest.
            settled = {k: v for k, v in settled.items() if k == aspect.key}
        except ValueError as e:
            if attempt == 0:
                error = str(e)
                continue
            raise CreatorError(
                f"I couldn't record that answer for "
                f"{aspect.label.lower()} ({e}) — try rephrasing it.") from e
        for g in gens:
            _log_call(state, g)
        return settled
    raise CreatorError("unreachable")  # pragma: no cover


def _transcript_lines(state: Interview) -> list[str]:
    """The recent conversation, for the ask prompt (spec R-3.1)."""
    lines = []
    for turn in state.turns[-MAX_TURNS_SHOWN:]:
        who = "AI" if turn.role == "ai" else "You"
        line = f"{who}: {turn.text}"
        if turn.role == "ai" and turn.options:
            line += f" (suggestions: {' | '.join(turn.options)})"
        lines.append(line)
    return lines


# ---------------------------------------------------------------------------
# R-3.3/R-3.6/R-3.8 — the steps
# ---------------------------------------------------------------------------
def _advance(state: Interview) -> None:
    """After a recorded step: point `current` at the next aspect to ask, or
    move to `offered` when nothing is left (spec R-3.6)."""
    nxt = next_aspect(state)
    if nxt is None:
        state.status = "offered"
        state.current = ""
    else:
        state.current = nxt.key
        state.status = "asking"


def ask(state: Interview, base_url: str = DEFAULT_BASE_URL,
        seed: Optional[int] = None) -> InterviewTurn:
    """One AI question about the current aspect (spec R-3.3, with one
    retry round like the record call). The state is unchanged on failure
    (R-3.8)."""
    aspect = (ASPECTS.get(state.current) if state.current
              else next_aspect(state))
    if aspect is None:
        raise CreatorError(
            "nothing left to ask — the covered aspects are done; press "
            f"{GENERATE_NOW}.")
    state.working = f"Asking about the {aspect.label.lower()}..."
    grammar = creator_grammar.get_question_grammar()
    error = ""
    gens: list[Generation] = []
    for attempt in (0, 1):
        prompt = build_ask_prompt(state, aspect)
        if error:
            prompt += (f"\n\nYour previous reply was unusable ({error}).\n"
                       "Reply again: ONE complete JSON object.")
        try:
            gen = complete(prompt, base_url=base_url,
                           max_length=ASK_TOKENS,
                           grammar=grammar, stage="ask",
                           prompt_version=ASK_VERSION, attempt=attempt,
                           seed=seed)
        except Exception as e:  # noqa: BLE001 — transport failure: no retry
            state.working = ""          # R-3.8: the marker never sticks
            raise CreatorError(
                f"the question step failed ({e}) — try again.") from e
        gens.append(gen)
        doc = parse_json(gen.text)
        try:
            if not isinstance(doc, dict):
                raise ValueError("not a JSON object")
            question = doc.get("question")
            options = doc.get("options")
            if not isinstance(question, str) or not question.strip():
                raise ValueError('"question" must be a non-empty string')
            if (not isinstance(options, list)
                    or not (2 <= len(options) <= 3)
                    or not all(isinstance(o, str) and o.strip()
                               for o in options)):
                raise ValueError('"options" must be 2-3 non-empty strings')
        except ValueError as e:
            if attempt == 0:
                error = str(e)
                continue
            state.working = ""
            raise CreatorError(
                f"the question step failed ({e}) — try again.") from e
        break
    for g in gens:                 # call records land on success only
        _log_call(state, g)
    state.working = ""
    turn = InterviewTurn(role="ai", text=question.strip(),
                         options=[o.strip() for o in options],
                         aspect=aspect.key)
    state.turns.append(turn)
    state.current = aspect.key
    return turn


def answer(state: Interview, text: str, base_url: str = DEFAULT_BASE_URL,
           seed: Optional[int] = None) -> None:
    """The user answered the current question; the record call maps it onto
    fields (spec R-3.3/R-3.5). State unchanged on failure (R-3.8)."""
    if not state.current:
        raise CreatorError("there is no open question to answer.")
    aspect = ASPECTS[state.current]
    user_turn = InterviewTurn(role="you", text=text, aspect=aspect.key)
    state.turns.append(user_turn)
    state.working = f"Writing down your {aspect.label.lower()}..."
    try:
        settled = _record_call(state, aspect, text, decide=False,
                               base_url=base_url, seed=seed)
    except Exception:
        state.turns.pop()          # R-3.8: byte-identical on failure
        state.working = ""
        raise
    for key, value in settled.items():
        st = _aspect_state(state, key)
        st.value = value
        st.status = "yours"
        st.note = ""
    state.working = ""
    _advance(state)


def decide(state: Interview, base_url: str = DEFAULT_BASE_URL,
           seed: Optional[int] = None) -> None:
    """"You decide" — the AI fills the current aspect, marked `ai` (R-3.5)."""
    if not state.current:
        raise CreatorError("there is no open aspect to decide on.")
    aspect = ASPECTS[state.current]
    state.turns.append(InterviewTurn(role="you",
                                     text="(You decide)", aspect=aspect.key))
    state.working = f"Deciding the {aspect.label.lower()}..."
    try:
        settled = _record_call(state, aspect, "", decide=True,
                               base_url=base_url, seed=seed)
    except Exception:
        state.turns.pop()
        state.working = ""
        raise
    for key, value in settled.items():
        st = _aspect_state(state, key)
        st.value = value
        st.status = "ai"
        st.note = ""
    state.working = ""
    _advance(state)


def skip(state: Interview) -> None:
    """Skip the current aspect: it stays out of the compiled prompt."""
    if not state.current:
        raise CreatorError("there is no open aspect to skip.")
    aspect = ASPECTS[state.current]
    st = _aspect_state(state, aspect.key)
    st.status = "skipped"
    state.turns.append(InterviewTurn(role="you",
                                     text="(skipped)", aspect=aspect.key))
    state.current = ""
    state.working = ""      # a local step leaves no marker behind
    _advance(state)


def go_deeper(state: Interview) -> None:
    """Unlock the optional aspects (spec R-3.6)."""
    state.deeper = True
    state.turns.append(InterviewTurn(role="you", text=GO_DEEPER))
    state.working = ""      # a local step leaves no marker behind
    _advance(state)


def fill_open(state: Interview, base_url: str = DEFAULT_BASE_URL,
              seed: Optional[int] = None) -> None:
    """Generate now: every still-open REQUIRED aspect is filled by the AI
    and marked `ai` (npc_maker's Generate-anytime rule, spec R-3.6)."""
    state.turns.append(InterviewTurn(role="you", text=GENERATE_NOW))
    while True:
        nxt = next_aspect(state)
        if nxt is None or not nxt.required:
            break
        state.current = nxt.key
        decide(state, base_url=base_url, seed=seed)
    _advance(state)


def edit(state: Interview, key: str, value: Any) -> None:
    """A hand edit from the draft panel: it becomes the user's own (R-7.1)."""
    aspect = ASPECTS.get(key)
    if aspect is None:
        raise CreatorError(f"there is no aspect {key!r}")
    try:
        checked = _validate_value(aspect, value)
    except ValueError as e:
        raise CreatorError(str(e)) from e
    st = _aspect_state(state, key)
    st.value = checked
    st.status = "yours"
    st.note = ""


def after_source(state: Interview, source: InterviewSource) -> list[str]:
    """A source was added mid-interview: its digest notes fill OPEN aspects
    as `source` (READ_THEN_ASK — nothing is invented), then the interview
    advances so there is always something to press (spec R-3.7)."""
    filled: list[str] = []
    for key, notes in (source.notes or {}).items():
        if key not in ASPECTS or not notes:
            continue
        st = _aspect_state(state, key)
        if st.status != "open":
            continue
        if ASPECTS[key].shape == "list":
            st.value = [n[:ASPECTS[key].max_chars]
                        for n in notes[:ASPECTS[key].max_items]]
        else:
            st.value = " ".join(notes)[:ASPECTS[key].max_chars]
        st.status = "source"
        st.note = source.name
        filled.append(key)
    if filled:
        state.turns.append(InterviewTurn(
            role="ai",
            text=f"From {source.name}: settled {', '.join(filled)}."))
    _advance(state)
    return filled

# ---------------------------------------------------------------------------
# R-5 — compile (deterministic, no LLM)
# ---------------------------------------------------------------------------
_PHRASES = {
    "purpose": "What happens here: {v}.",
    "size": "Size and shape: {v}.",
    "mood": "Mood: {v}.",
    "light": "Light: {v}.",
    "objects": "Notable objects: {v}.",
    "occupants": "Occupants: {v}.",
    "exits": "Exits: {v}.",
    "materials": "Materials and era: {v}.",
}

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}


def compile_prompt(state: Interview) -> str:
    """The assembled scene prompt: one phrase per settled aspect, in kind
    order; skipped/open aspects are left out (spec R-5.1)."""
    parts = []
    for a in SCENE_KIND:
        st = state.aspects.get(a.key)
        if st is None or st.status in ("open", "skipped"):
            continue
        if st.value in (None, "", []):
            continue
        v = ("; ".join(st.value) if isinstance(st.value, list)
             else str(st.value))
        parts.append(_PHRASES[a.key].format(v=v))
    return " ".join(parts)


def _slug(phrase: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", phrase.lower()).strip("_")[:64] or "item"


def compile_intent(state: Interview) -> Optional[IntentOutput]:
    """The draft intent (spec R-5.2): style words from mood/light/materials,
    items from the objects/occupants phrases. `room` stays null — generation
    re-runs extraction from the prompt (D-1). None when nothing is settled
    enough to inventory."""
    items: list[IntentItem] = []
    for key in ("objects", "occupants"):
        st = state.aspects.get(key)
        if st is None or not isinstance(st.value, list):
            continue
        for phrase in st.value:
            words = str(phrase).strip().split()
            count = 1
            if words and words[0].lower() in _NUMBER_WORDS:
                count = _NUMBER_WORDS[words[0].lower()]
                words = words[1:]
            items.append(IntentItem(type=_slug(" ".join(words)),
                                    count=max(1, min(count, 12))))
    if not items:
        return None
    style: list[str] = []
    for key in ("mood", "light", "materials"):
        st = state.aspects.get(key)
        if st is not None and isinstance(st.value, str) and st.value.strip():
            # the aspects are full sentences — carry them whole (a 40-char
            # chop produced mid-word fragments in the recorded intent,
            # found live on "Inner Sanctum", 2026-12-18); the model's
            # validator caps each string at STYLE_MAX
            style.append(st.value.strip()[:STYLE_MAX])
    return IntentOutput(items=items[:24], style=style[:8])


def dry_run(state: Interview,
            catalog: Optional[dict[str, list[str]]] = None) -> list[str]:
    """Offline warnings before save (spec R-5.3). `catalog` maps type ->
    aliases; None means load the real catalog (best effort)."""
    warnings: list[str] = []
    for a in SCENE_KIND:
        if a.required and state.aspects[a.key].status in ("open", "skipped"):
            warnings.append(f"{a.label.lower()} is not settled — it will be "
                            "left out of the prompt.")
    if catalog is None:
        try:
            from engine.catalog import CATALOG
            catalog = {t: list(getattr(e, "aliases", None) or [])
                       for t, e in CATALOG.items()}
        except Exception:  # noqa: BLE001 — offline best effort
            catalog = None
    if catalog is not None:
        for key in ("objects", "occupants"):
            st = state.aspects.get(key)
            if st is None or not isinstance(st.value, list):
                continue
            for phrase in st.value:
                toks = [w for w in _slug(phrase).split("_") if w]
                forms = set()
                for w in toks:
                    forms.add(w)
                    if w.endswith("s"):
                        forms.add(w[:-1])
                known = any(f == t or f in (als or [])
                            for f in forms for t, als in catalog.items())
                if not known:
                    warnings.append(f'"{phrase}" is not in the object '
                                    "catalog — the builder will place it as "
                                    "a generic shape unless it matches a type.")
    return warnings


# ---------------------------------------------------------------------------
# R-6 — save to definition file
# ---------------------------------------------------------------------------
def save_definition(project_dir: str, state: Interview, prompt: str,
                    intent: Optional[IntentOutput]) -> Any:
    """The review page's Save: a timestamped snapshot under
    `<project>/definitions/` — never overwritten (spec R-6.1)."""
    d = userdata.project_path(project_dir) / "definitions"
    d.mkdir(parents=True, exist_ok=True)
    title = state.title or "scene"
    base = (userdata.slugify(title)
            + "-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    path = d / f"{base}.json"
    n = 2
    while path.exists():          # snapshot convention: never overwrite
        path = d / f"{base}-{n}.json"
        n += 1
    doc = {
        "schema_version": 1,
        "title": title,
        "prompt": prompt,
        "intent": (intent.model_dump() if intent is not None else None),
        "aspects": {k: v.model_dump() for k, v in state.aspects.items()},
        "sources": [s.name for s in state.sources],
        "interview_id": state.id,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False),
                    encoding="utf-8")
    return path

# ---------------------------------------------------------------------------
# R-7.1 — live state IO (<project>/interview.json) and source text storage
# ---------------------------------------------------------------------------
INTERVIEW_FILE = "interview.json"
SOURCE_DIR = "interview_sources"


def load_state(project_dir: str) -> Optional[Interview]:
    """The project's live interview state, or None when none was started
    (spec R-7.1: `<project>/interview.json`)."""
    path = userdata.project_path(project_dir) / INTERVIEW_FILE
    if not path.is_file():
        return None
    try:
        return Interview.model_validate_json(
            path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001 — a corrupt state is user-facing
        raise CreatorError(
            f"the interview state file is damaged ({e}) — delete "
            f"{INTERVIEW_FILE} in the project folder to start over.") from e


def store_state(project_dir: str, state: Interview) -> Path:
    """Persist the live state (including the `working` marker) — the step
    that outlives a dropped stream (spec R-7.4)."""
    state.updated_at = datetime.now().isoformat(timespec="seconds")
    path = userdata.project_path(project_dir) / INTERVIEW_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    # WB-047 #45.7: atomic — a concurrent orphan/lineage check reading the
    # state during a step's store must never see a half-written file
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(state.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def save_source_text(project_dir: str, source: InterviewSource,
                     text: str) -> Path:
    """A source's raw text beside the state (`interview_sources/<id>.txt`)."""
    d = userdata.project_path(project_dir) / SOURCE_DIR
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{source.id}.txt"
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# R-3.7/R-7 — the source digest (reuses the record grammar: a text aspect's
# note is one string, a list aspect's note is an array of phrases — so
# validated_set checks digest output with the exact same code path)
# ---------------------------------------------------------------------------
DIGEST_TOKENS = 900
DIGEST_VERSION = "wb040-digest-1"

DIGEST_RULES = (
    "You read a reference document for an interview that plans a single\n"
    "room for a 3D scene builder. Reply with ONE JSON object and nothing\n"
    "else:\n"
    '{"set": {aspect_key: value, ...}}\n'
    "Keys must be from: purpose, size, mood, light, objects, occupants,\n"
    "exits, materials. A text aspect's value is ONE string saying what the\n"
    "document states about it; a list aspect's value is an array of short\n"
    "phrases (max 8, each max 600 chars), one per item the document lists.\n"
    "- Record ONLY what the document states. Never invent, never fill gaps\n"
    "  from your own imagination (the READ_THEN_ASK rule).\n"
    "- Omit every aspect the document says nothing about.\n"
    '- An empty {"set": {}} is a valid reply when the document is not\n'
    "  about the scene.\n"
    "- Valid JSON only; no markdown; no comments."
)


def build_digest_prompt(state: Interview, name: str, text: str) -> str:
    settled = "\n".join(_draft_lines(state)) or "(nothing settled yet)"
    return (
        f"{DIGEST_RULES}\n\n"
        f"Settled so far (do not contradict these; note conflicts as part\n"
        f"of the value text):\n{settled}\n\n"
        f"The document, {name!r}:\n{text}"
    )


def digest_source(state: Interview, name: str, text: str,
                  base_url: str = DEFAULT_BASE_URL,
                  seed: Optional[int] = None) -> InterviewSource:
    """Read one source document: the digest call notes what it says per
    aspect, open aspects are filled as `source` (READ_THEN_ASK — never
    invented), and the interview advances (spec R-3.7). The state is
    unchanged on failure (R-3.8)."""
    state.working = f"Reading {name}..."
    try:
        gen = complete(build_digest_prompt(state, name, text),
                       base_url=base_url, max_length=DIGEST_TOKENS,
                       grammar=creator_grammar.get_record_grammar(),
                       stage="digest", prompt_version=DIGEST_VERSION,
                       seed=seed)
        values = validated_set(parse_json(gen.text), asked=None)
    except CreatorError:
        state.working = ""
        raise
    except Exception as e:  # noqa: BLE001 — one message for the user
        state.working = ""
        raise CreatorError(
            f"reading {name} failed ({e}) — try again.") from e
    source = InterviewSource(
        name=name, chars=len(text),
        notes={k: (v if isinstance(v, list) else [v])
               for k, v in values.items()},
        digested=True)
    state.sources.append(source)
    state.working = ""
    _log_call(state, gen)
    after_source(state, source)
    return source
