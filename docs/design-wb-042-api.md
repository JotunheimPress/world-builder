# Design — WB-042: World Builder API v1 (for cross-app callers)

**Status:** design note, 2026-12-09 — owner-approved direction (this
conversation). Follows the development cycle: spec next
(`spec-wb-042-api.md`), mirrored to a `type:requirement` issue for
Brian's review before any code.

## Problem

World Builder is browser-only: the pytincture page talks to the server
through BFF modules, plus a handful of ad-hoc unauthenticated `/api/…`
routes bolted into `build_app()`. External apps cannot use it. The
driving use case (owner, 2026-12-09): a Mythwarden player/GM working a
campaign wants a map or a walkable 3D scene — they write (or already
have) a text description of the place, click a button in Mythwarden,
world-builder generates and builds it, and Mythwarden reports back what
was created and where. If the user then opens World Builder itself, the
generation must appear in the History list like any other.

## Survey — how the sibling apps already do this

Brian has built the inter-app pattern twice; WB-042 adopts it rather
than inventing a third dialect.

- **npc_maker `/api/v1`** (`pantheon_web/api_v1.py`, N2_PLAN S-5/S-6) —
  the full-strength reference: jp-auth bearer tokens per project checked
  against jp-auth's JWKS through `bifrost.auth.fastapi`; per-project
  role table (`services/access.py`); client manifests (`Jotunheim-Client`
  header narrowing, never widening, `services/manifests.py`);
  problem+json (RFC 9457) errors with stable `type` URNs; a `RULES`/
  `ACTS` table where every route declares its authorization rule once
  (a test walks every route); committed `openapi/v1.json` + drift test;
  additive-only versioning; `revision` optimistic concurrency.
- **narrative_engine campaign API** (`campaign/api.py`, jp-parent#13) —
  the same conventions, staged lighter: `/api/v1/projects/{project_id}/…`,
  problem+json (`urn:narrative-engine:problem:*`), cursor-paged lists
  (`?limit=&cursor=` → `{items, next_cursor}`), SSE for streaming turns,
  committed OpenAPI + drift test. Its router imports nothing from the
  app — everything arrives in a deps dataclass, and `tenant(project_id)`
  is the documented auth seam (#14) where Bearer checks will land.
- **mythwarden as a client** (`catalog.py`) — the consumer side: one
  httpx client per dependency, base URL from env, one `_call()` mapping
  HTTP status → typed exceptions with human words, and a `use_transport()`
  seam so tests inject a fake. ComfyUI clients
  (`npc_maker/services/comfy/client.py`,
  `narrative_engine/services/comfyui.py`) are the same shape for
  image generation.

**Conclusion:** the ecosystem's final auth solution is jp-auth-based
(the npc_maker model — mythwarden already speaks jp-auth; narrative_engine
carries `tenant()` as its future auth seam). WB-042 adopts jp-auth for
its API from day one, with npc_maker's conventions and narrative_engine's
deps-injected router shape.


## Decisions

**D-1 — Conventions.** REST/JSON under `/api/v1/projects/{project_id}/…`,
additive-only within v1; errors are `application/problem+json` with
`urn:world-builder:problem:*` types (`not-found` 404, `refused` 400,
`invalid-request` 422, `unavailable` 503); lists are cursor-paged
(`?limit=&cursor=` → `{items, next_cursor}`); the OpenAPI document is
committed as `openapi/v1.json` with a drift test; a `RULES`-style table
gives every route its authorization rule, checked by a test.

**D-2 — Auth: jp-auth from day one, roles later.** Every API call
requires a jp-auth access token (`Authorization: Bearer …`), verified
against jp-auth's keys exactly as npc_maker does (`bifrost.auth.fastapi`
`caller()` over a JWKS cache). v1 checks *validity*, not per-project
roles — world-builder has no per-user project store yet. Role checks and
client manifests are deferred phases, added additively (the route-rule
table is where they will land). Dev override: `WB_API_AUTH=0` disables
token checks for local bring-up (default on).

**D-3 — Generation is a job, not a stream.** The pipeline (LLM →
drawio plan → Godot build) is minutes-long with chunky stages and little
intermediate text, and the caller (Mythwarden) is click-and-come-back:

    POST /api/v1/projects/{p}/generations        → 202 + Generation
    GET  /api/v1/projects/{p}/generations/{id}   → status + stages
    GET  /api/v1/projects/{p}/generations        → cursor-paged list

The generation runs as an in-process asyncio job (the `MemoryJobs`
precedent: cancel-aware, one LLM at a time — KoboldCPP is single-tenant,
so jobs queue). Status and stages persist **in the same history index
the UI reads** (`scenestate.record_generated` / `update_generated` /
`list_generated`), so a page reload doesn't lose track, and a process
restart mid-run marks the job `failed: interrupted` (re-run is a later
phase). The terminal payload is the **report**: artifact locations —
project folder, `godot/` build path and scene file, `drawio/` snapshot,
PNG — the same data a History row shows. SSE progress is explicitly out

**D-4 — One code path.** The API and the BFF share the same engine
packages and the same history store; `POST /generations` goes through
`engine.scene_pipeline` exactly as the page does. A generation created
via the API is indistinguishable in the World Builder UI — it appears in
History (R-17). The pytincture page and its BFF modules are untouched.

**D-5 — Input: description or prompt.** The create call accepts either
a full text description of the place (the Mythwarden case — skips the
interview stage) or a minimal prompt that runs the existing intent flow.
Which mode was used is recorded on the history payload.

**D-6 — Scope of v1.**

| Resource | Verbs | Notes |
|---|---|---|
| projects | GET (list, get) | scene-lineage folders under the user data root; read-only |
| generations | POST, GET (list, get) | the kick-off/report pair; 202 on create |
| artifacts | GET (list) | read-only file listing per project (the WB-041 tree data, minus deletion) |
| health | GET | unauthenticated, per ecosystem convention |

Explicitly **not** in v1: file deletion, drawio editing, role/manifest
management, project deletion, any write to the user data root other than
what generation itself produces.

## The Mythwarden flow, end to end

1. GM writes "The Golden Goose Tavern" in Mythwarden, clicks
   *Generate scene* → Mythwarden `POST`s the description with its
   jp-auth token (`Jotunheim-Client: mythwarden` header reserved for the
   manifest phase).
2. World Builder queues the job, returns `202` + `{id, status: "queued"}`.
3. Mythwarden polls `GET …/generations/{id}` every few seconds; status
   moves `queued → generating → planning → building → done`.
4. `done` carries the artifact report; Mythwarden shows where the Godot
   project landed under the user data root.
5. When the GM opens World Builder, the generation is in History with
   the file tree attached (WB-041), and can be rebuilt, restored or
   deleted with the normal tools.

## Risks and notes

- **LLM contention**: KoboldCPP serves one generation at a time;
  concurrent jobs queue (visible as `queued`). The page's own
  generations share the same queue — one lane, one truth.
- **Long builds**: Godot build stages have their own failure modes
  (WB-031's watcher); job failure surfaces in the status payload with
  the stage that failed — `failed` is a status on the resource, not an
  HTTP error.
- **Loopback vs LAN**: the API rides the same uvicorn app as the page
  (port 7880). The page stays loopback-first; API authentication is
  what makes wider exposure safe later. `JP_AUTH_URL` joins the
  container env alongside `KOBOLD_URL`/`FORTUNA_URL`.
- **bifrost dependency**: world-builder gains `bifrost` (the vendored
  dependency pattern npc_maker and stack-ui already use) for JWKS
  verification — a small, well-tested surface.

of v1; it can be added additively later without breaking polling clients.
