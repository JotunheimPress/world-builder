# Design — WB-043: External interviews (the guided flow over `/api/v1`)

**Status:** design note, 2026-12-09 — owner-approved direction. Spec next,
mirrored to a `type:discussion` issue before code.
**Related:** WB-040 (Guided Scene Generation), WB-042 (`/api/v1`), npc_maker
N2_PLAN S-5/S-6 (the interview API precedent), jp-auth.

## Problem

WB-042 D-5 deliberately skipped the interview: an API generation takes a
description or a prompt, never the questions. The owner decision
(2026-12-09) goes further: **users must have the LLM-assisted process no
matter where they are** — a Mythwarden player/GM should be presented with
*our* questions, answer them inside Mythwarden, and get the generated scene
(definition, drawio, PNG, Godot files) without ever opening World Builder.

The tension this design resolves: the live interview is adaptive (the LLM
phrases each question from context, go-deeper is per-aspect), which resists
a static "single-request survey". 

## Survey — the sibling precedent already solves this

npc_maker already exposes the full LLM-assisted interview over its API
(`pantheon_web/api_v1.py`):

- `POST /api/v1/projects/{pid}/interviews` (start) → 201 `{id, state}`
- `GET …/interviews/{id}` — state: current aspect, statuses, provenance
- `POST …/interviews/{id}/sources` — add a document (SSE: digest + fill)
- `POST …/interviews/{id}/next` — the next question, an LLM call (SSE)
- `POST …/interviews/{id}/answer` — answer / you-decide / skip (SSE)
- `PUT …/interviews/{id}/aspects/{key}` — hand edit, becomes `yours`
- `POST …/interviews/{id}/generate` — stop asking, AI fills the rest
- `DELETE …/interviews/{id}`

All jp-auth'd, manifest-narrowed, OpenAPI-committed, route-walk tested.
**Mythwarden already speaks this dialect.** WB-042 adopted npc_maker's API
conventions rather than inventing a third one; WB-043 does the same for the
interview. A "static survey" endpoint is unnecessary: the adaptive protocol
over the wire *is* the feature, and any frontend becomes a thin client.

## Decisions

**D-1 — Adopt the npc_maker interview-API shape for WB scenes.** Same verb
set, SSE for model-call steps (parity with npc_maker and narrative_engine),
problem+json errors, committed OpenAPI + drift test, RULES-table route
authorization. jp-auth comes free from WB-042's layer.

**D-2 — One code path.** The API routes drive `engine/creator.py` directly
(`ask` / `answer` / `decide` / `skip` / `fill_open` / `after_source`) against
the same persisted state (`interview.json`) the page uses. The pytincture
page's BFF and the API are two clients of one engine (the WB-042 D-4 rule).
An interview run through Mythwarden is indistinguishable in World Builder's
own History/Creator UI.

**D-3 — Verb mapping (WB's creator vs npc_maker's).** WB's interview adds
verbs npc_maker's API never exposed: `deeper` (go-deeper on optional aspects)
and `dry_run`/review specifics. The endpoint set:

| Verb | Route | Notes |
|---|---|---|
| start | `POST /api/v1/interviews` | `{title}` → 201 `{id, state}` |
| state | `GET /api/v1/interviews/{id}` | aspects, provenance, current, in-flight |
| ask | `POST …/{id}/next` | SSE — the LLM ask for the current aspect |
| answer | `POST …/{id}/answer` | SSE — `{text, action: answer\|you-decide\|skip}` |
| deeper | `POST …/{id}/deeper` | SSE — optional-aspect second pass |
| edit | `PUT …/{id}/aspects/{key}` | hand edit → provenance `yours` |
| finalize | `POST …/{id}/generate` | compile prompt+intent, save definition, kick a generation → `{generation_id}` |

`finalize` returns the WB-042 generation id; Mythwarden's second half
(poll `GET /generations/{id}` → artifact report) is already specced.

**D-4 — Interview state home before a project exists.** npc_maker scopes
interviews under a project; WB mints the project folder at first save. WB-043
introduces a **drafts area** (`<user root>/world-builder/drafts/<interview_id>/`)
holding `interview.json` from the start; first save adopts it into
`<project>/` (moving the file, keeping the id in the report). The page's own
new-interview flow may adopt the same home later (additive, not required).

**D-5 — Scoping and auth.** Interviews are scoped to the jp-auth tenant
(user), not a project — there is no project until first save. `Jotunheim-Client`
manifest narrowing applies as in npc_maker (a mythwarden manifest gets exactly
the interview + generations surface).

**D-6 — The GPU lane is shared, not new.** Interview model calls already
serialize on the creator step lock; WB-039's map draws will join the same
process-wide regime. An external interview is one more client of one lane —
no new concurrency, no second queue.

**D-7 — Restart and resume.** Drafted state persists under the drafts area;
a reload (page or API client) resumes the same interview (the R-7d
completed-card precedent); the in-flight marker + step-lock rule is
authoritative exactly as on the page.

**D-8 — Deferred, additive: batch profile.** A low-round-trip survey mode
(ask all aspects in one pass, collect, submit) can be added later on the same
resource. Not needed while the interactive protocol exists.
