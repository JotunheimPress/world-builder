# WB-030 — Fortuna second reviewer: design

**Status:** proposed (requirements in `spec-wb-030-fortuna-reviewer.md`)
**Date:** 2026-11-19
**Origin:** WB-029 slice 5 spike (`engine/fortuna_review.py`, shipped
`4c88275`); Bill's direction that the scene LLM and Fortuna run **at the same
time** — concurrent operation is a requirement, not an optimization.

## 1. What this is

A semantic review layer for the World Builder pipeline. ai-stack's **Fortuna**
(JevK5 4B GGUF on llama.cpp, `/v1/systemone` typed-decision shape) answers
hand-written yes/no and score questions about compact scene *facts* in
~0.4 s on a 4B model — versus 30–60 s for a main-LLM review pass. The
deterministic catalog (WB-025) enforces invariants but cannot catch semantic
layout problems; the live 2026-11-19 runs showed exactly those (fireplace and
door on the same wall, hearth-wall placement). Fortuna checks them for
almost nothing. The main LLM stays responsible for generative fixes.

## 2. Why a separate model is the right tool

- **Cost:** a review pass against KoboldCPP competes with generation for the
  same context window and 30–60 s of latency. Fortuna answers in under a
  second and shares nothing with the generation path.
- **Shape:** the questions are label problems ("is a door on the hearth wall
  a problem here?") — exactly what TypeSafe's `/v1/systemone` exists for.
  Prompting KoboldCPP for a label and regex-parsing the reply is the
  anti-pattern Fortuna replaces.
- **Swappability:** the engine behind `fortuna:8009` is replaceable by
  ai-stack without World Builder knowing (JevK5 today; the CLAUDE.md documents
  the Kev alternative). WB only owns the question set and the verdict
  handling.

## 3. Concurrent operation (Bill's requirement)

The scene-generation LLM (KoboldCPP) and Fortuna are separate processes on
separate engines and **must run simultaneously**:

- ai-stack already provisions for this: `fortuna/models.table` defaults the
  q4 model (2.7 GB) on the 12 GB 4070 *expressly to share VRAM with
  KoboldCPP*, and the q8 (4.5 GB) on the Strix Halo's unified memory.
- World Builder never serializes the two: the second-opinion call is an
  independent HTTP client with its own timeouts (3 s health / 8 s ask) and
  must work **while a generation is in flight** (the pipeline runs in an
  executor; Fortuna is a separate endpoint — the spike already satisfies
  this; the spec pins it as a tested behavior).
- **Open verification item (V-1):** measured VRAM with both models loaded on
  the 4070 (`nvidia-smi` during a generation + a second-opinion call), and
  `stack doctor` reporting both backends. If the q4 + KoboldCPP combination
  exceeds the card, the mitigation is a smaller KoboldCPP quant — not
  serializing the apps.

## 4. Decisions — SETTLED on review, 2026-11-19 (Bill)

D1 advisory-first confirmed (hearth-wall rule becomes the first enforced
constraint once verdict trust is established); D2 threshold confirmed at
0.75, adjust later; D3 initial set = the spike's four, grow spec'd;
D4 confirmed as specced.

| # | Question | Recommendation | Rationale |
|---|---|---|---|
| D1 | Advisory vs enforced | **Advisory** for the first slice — CONFIRMED; hearth-wall rule first to enforce once trust is established; promotion into solver constraints ("door must not share the hearth wall") is a later slice gated on verdict-trust measurement | JevK5's accuracy numbers are self-reported (per `fortuna/CLAUDE.md`); auto-enforcing on an uncalibrated model is premature |
| D2 | Confidence thresholds | Always report; mark a verdict **actionable** only at p ≥ 0.75 (env `FORTUNA_ACTION_THRESHOLD`); below that it renders informational | Avoids whack-a-mole from low-confidence answers while keeping the raw data visible | **CONFIRMED**
| D3 | Question set growth | **CONFIRMED.** Initial set = the spike's four (proven). Each new question is a spec'd, hand-written, unit-tested change. Candidates: sconce spacing, chandelier centering, chair-facing-hearth, window count vs room size | Mirrors the WB-027 grammar discipline — no runtime question generation |
| D4 | Pipeline position | **CONFIRMED.** (a) on-demand button (shipped), (b) **auto post-generate** — non-blocking, after the catalog payload, verdicts appended to the notes area without delaying the scene reveal, (c) **not** on every review edit | Review edits fire per drag; a 0.4–1 s call per drag is chatter, and verdicts don't change until the layout settles |

## 5. What carries forward from the spike

`engine/fortuna_review.py` (client, `scene_state`, subject-gated
`scene_questions`, `review_scene`), `POST /api/scene/second-opinion`, the
"2nd opinion" toolbar button, and the 7 stubbed-transport tests are the
R-baseline. The spec builds on them; nothing is redone.

## 6. Out of scope

- Prompting Fortuna to *generate* anything (it never generates — by design).
- Auto-fixing scenes from verdicts (belongs to the main LLM path, later).
- Any question whose subject requires new pipeline data (e.g. chair facing
  needs placement metadata surfaced in the facts — noted as a dependent task
  when chair-facing ships).
