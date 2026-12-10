# Spec — WB-042: World Builder API v1

**Status:** spec, 2026-12-09 — derived from
`design-wb-042-api.md` (owner-approved). Acceptance is checked against
these requirements, not ad-hoc. Numbered, testable; amendments are
recorded in this file and noted in the issue.

## 1. Surface and conventions

- **R-1** The API mounts a FastAPI router under `/api/v1` built by a
  `build_router(deps)` factory; the router imports nothing from the
  service module — everything arrives in a `WBDeps` dataclass
  (history store accessor, project folder resolver, generation starter,
  auth verifier), the narrative_engine `CampaignDeps` shape.
- **R-2** Resource paths are `/api/v1/projects/{project_id}/…`;
  `project_id` is a scene-lineage folder name under the user data root
  (`~/jotunheimPress/world-builder/<project>/`), slug-validated like a
  history id.
- **R-3** v1 is additive-only: no route changes meaning or removes
  fields within v1.
- **R-4** Errors are `application/problem+json` (RFC 9457) with stable
  `type` URNs under `urn:world-builder:problem:`: `not-found` (404),
  `refused` (400), `invalid-request` (422), `unavailable` (503, with
  `Retry-After`). Validation errors under `/api/v1/` use
  `invalid-request`; the page's existing `/api/…` routes keep their
  current shapes.
- **R-5** Lists are cursor-paged: `?limit=` (default 50, max 200) and
  `?cursor=` (last id of the previous page) → `{"items": [...],
  "next_cursor": str | null}`, newest-first by the resource's natural
  order.
- **R-6** The OpenAPI document for the router is committed as
  `openapi/v1.json`, regenerated with `python -m <module>`, and a test
  fails when it drifts from the code (npc_maker/narrative_engine
  pattern).

## 2. Authentication

- **R-7** Every `/api/v1` call except `GET /api/health` requires a
  jp-auth access token: `Authorization: Bearer <jwt>`, verified against
  jp-auth's JWKS via `bifrost.auth.fastapi` (the npc_maker `caller()`
  pattern). A missing/expired/invalid token is `401` problem
  `auth-required` / `auth-refused` (bifrost's types).
- **R-8** v1 does not enforce per-project roles or client manifests;
  the route-rule table (`RULES`) exists from day one with a `token`
  rule for every route, and a test walks every route and fails on one
  without a rule — the seam where roles/manifests land later.
- **R-9** `WB_API_AUTH=0` disables token verification (dev bring-up);
  the default (unset or `1`) enforces it. When disabled, the caller is
  anonymous and every rule passes.

## 3. Projects

- **R-10** `GET /api/v1/projects` lists scene-lineage folders under the
  user data root: `items` of `{id, name (title-cased from the folder),
  created (folder mtime), counts: {drawio, godot_builds, files}}`,
  cursor-paged (R-5). Empty/missing root → an empty page, not an error.
- **R-11** `GET /api/v1/projects/{id}` returns one project with the
  same shape plus an artifact summary; an unknown folder is 404
  `not-found`.

## 4. Generations (the kick-off/report pair)

- **R-12** `POST /api/v1/generations` starts a generation and answers `202`
  with `{id, status: "queued", input_mode, project_id: null, created_at}`.
  Body: `{"description": str}` (full scene description — skips the
  interview) **or** `{"prompt": str}` (runs the intent flow); exactly one
  is required, otherwise `422`; optional `seed`.
- **R-13** The generation runs in-process as an asyncio job through
  `engine.scene_pipeline` (the same entry the page uses). Jobs run one
  at a time (KoboldCPP is single-tenant); later calls queue and report
  `status: "queued"` with their position.
- **R-14** Status persists in the shared history index
  (`scenestate`): the job's history payload carries `api_status`
  (`queued | generating | planning | building | done | failed`),
  `api_stage` detail, and the input mode (`description`/`prompt`). A
  `GET` reads the index; a page reload shows the same state.
  `project_id` is `null` until the job mints the project folder
  (when the first artifact is saved), then it is the folder's id.
- **R-15** `GET /api/v1/generations/{gen_id}` answers the generation
  resource: `{id, status, stage, input_mode, project_id, created_at,
  updated_at, error (on failed), result (on done)}`. Unknown id is
  404 `not-found`. `GET /api/v1/generations` lists them, cursor-paged,
  newest first, with an optional `?project_id=` filter.
- **R-16** On success the `result` object is the artifact report:
  `{project_id, project_folder, godot: {path, scene_file} | null,
  drawio: {path} | null, png: {path} | null, files: n}` — paths relative
  to the user data root, the same locations the History row shows.
  `png` is `null` for API generations (the PNG export is captured by the
  browser pane, which an API caller doesn't have).
- **R-17** A generation created through the API appears in the World
  Builder History list exactly like a page-created one (same store,
  same row shape).
- **R-18** `failed` is a status on the resource, not an HTTP error: the
  `GET` answers `200` with `status: "failed"`, `stage` naming where it
  stopped, and `error` with a human reason. A process restart mid-run
  marks running jobs `failed` with `stage: "interrupted"` (checked at
  startup).

## 5. Artifacts (read-only)

- **R-19** `GET /api/v1/projects/{id}/artifacts` lists the project's
  files as a flat, cursor-paged list: `{path (relative to the project
  folder), size, kind (drawio|png|godot|other), modified}` — the data
  behind the WB-041 file tree, without deletion or write verbs.
- **R-20** No v1 route deletes, renames or writes any user file;
  traversal outside the project folder (the WB-041 guard) is refused
  with 404.

## 6. Quality gates

- **R-21** A route-table test walks every `/api/v1` route and fails if
  any lacks a `RULES` entry (R-8) — run with the full suite.
- **R-22** The OpenAPI drift test (R-6) passes; the committed document
  matches the router.
- **R-23** All tests run with `WB_API_AUTH=0` (fakes instead of a live
  jp-auth), plus at least one test proving the auth dependency rejects
  a missing token when enabled. The full suite (407 + new) stays green,
  and the guard tests for `appcode/wb.py` still pass untouched.

## Amendments

- **A-1 (2026-12-09, before implementation):** generations are
  **top-level** resources (`/api/v1/generations`), not nested under
  `/projects/{id}/…`. Reason: in World Builder a generation *creates*
  its project — the scene-lineage folder is minted when the first
  artifact is saved, so a new generation has no project id yet
  (the Mythwarden "generate my tavern" case). `project_id` on the
  resource fills in when the folder exists; project-scoped listing
  stays available as `GET /api/v1/generations?project_id=…`. R-12,
  R-14, R-15, R-16 updated in place.
- **A-2 (2026-12-10, live-run finding):** the `done` result also carries
  **`definition: {path}`** — the job snapshots its input text into the
  project's `definitions/` folder (`creator.save_definition`, minimal
  `Interview`, `intent: null`), so the definition can be restored into
  the page's flow exactly like a page-created one. Reason: without it an
  API generation leaves "no Definitions" on the History row and nothing
  restorable into the Plan view (owner finding, 2026-12-10). Also from
  the same live run: a generation must NOT mint a second history record
  (`scenestate.build_payload` now merges into the caller's record when
  given `history_id`, and leaves the page's staging state `LAST`
  alone), and History rows match their project folder by the record's
  `project_dir` before the built-name/title heuristics.
