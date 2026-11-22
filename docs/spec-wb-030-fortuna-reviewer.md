# Spec — WB-030: Fortuna second reviewer

**Design:** `design-wb-030-fortuna-reviewer.md` (decisions D1–D4 settled there)
**Baseline:** WB-029 slice 5 spike (`engine/fortuna_review.py`, `4c88275`)
**Contract source:** `ai-stack/fortuna/server.py` (`/v1/systemone`, `/health`)

Baseline carried forward (already shipped and tested in the spike): the
`FortunaClient` (graceful-absence contract), `scene_state`,
subject-gated `scene_questions`, `review_scene`,
`POST /api/scene/second-opinion`, the toolbar button, and the 7
stubbed-transport tests. The requirements below extend that baseline.

## R-1 — Concurrent operation (Bill's requirement, first-class)

- **R-1.1** A second-opinion call succeeds **while a generation is in
  flight**: the two paths share no locks, no executors, and no event-loop
  time. Test: start a stubbed generation that blocks 5 s, issue a
  second-opinion call with a stubbed Fortuna, assert it completes without
  waiting for the generation.
- **R-1.2** World Builder never requires exclusive GPU access and never
  sets or assumes KoboldCPP/Fortuna serialization. All timeouts are the
  client's own (3 s health / 8 s ask); no global "GPU busy" gate exists for
  second opinions.
- **R-1.3** Verification item **V-1** (manual, once on the 4070): both
  models loaded, run a generation and a second-opinion call
  concurrently, record `nvidia-smi` headroom; record the result in this
  spec. If q4 + KoboldCPP do not fit, mitigation is a smaller KoboldCPP
  quant — never serialization.
- **V-1 RECORDED 2026-11-20 (RTX 3060, 12 GB — card corrected; the first
  recording mislabeled it from the docs' reference machine):** KoboldCPP
  Qwen3.5-9B Q4_K_M (5848 MiB) + Fortuna jevk5-4b-q4 llama-server
  (3348 MiB) loaded concurrently — `nvidia-smi`: 11163/12288 MiB used,
  ~1.1 GiB headroom with the desktop session also on the card. Live
  second-opinion round trip through WB: **0.282 s** (health + ask, 2
  questions). Both models coexist comfortably; no serialization needed.
  Re-measured after the `stack install all` layout migration (model moved
  to `$ECO/koboldcpp/models/`, container recreated on the new mount).

## R-2 — Advisory verdicts with an actionable threshold (D1, D2)

- **R-2.1** Verdicts are review notes only. Nothing in the pipeline mutates
  a scene, a mount, or a build input because of a Fortuna answer.
- **R-2.2** Each opinion carries `p` (the model's probability for its
  answer). Opinions with `p >= FORTUNA_ACTION_THRESHOLD` (env, default
  `0.75`) render marked **actionable**; the rest render informational.
- **R-2.3** Missing/odd probability fields render informational with the
  raw answer; a malformed answer never fails the review.

## R-3 — Question set discipline (D3)

- **R-3.1** The question set stays hand-written and fixed in
  `scene_questions()`; adding one requires: a spec line here, the gating
  rule, the criteria text, and a unit test asserting the gate both fires
  and does not fire. No runtime question generation, ever.
- **R-3.2** The initial set is the spike's four (hearth-wall conflict,
  table crowding, windowless room, plausibility score). Candidate backlog
  (not in scope until spec'd): sconce spacing, chandelier centering,
  chair-facing-hearth, window count vs room size.

## R-4 — Pipeline position (D4)

- **R-4.1** On-demand: the existing toolbar button and endpoint stay as
  shipped.
- **R-4.2** Auto post-generate: after a successful generation the page
  issues one second-opinion call **without blocking the scene reveal**;
  verdicts append to the notes area as they arrive. Failures/skips render
  at most one quiet line. The call is skipped when the prompt is identical
  to the previous auto-run's (same scene, no new opinion needed).
  *Amended 2026-11-22 (user feedback): the auto-run toggle and its
  checkbox are REMOVED — auto second opinions are always on.*
- **R-4.3** No second-opinion call on review edits (per-drag chatter).
  The button covers on-demand re-review.

## R-5 — Configuration

- **R-5.1** `FORTUNA_URL` (env): default `http://127.0.0.1:8009` on the
  host; container deployments set `http://fortuna:8009` (documented in
  `frontend.json`-adjacent docs, no code default change).
- **R-5.2** `FORTUNA_ACTION_THRESHOLD` (env, default `0.75`); invalid
  values fall back to the default with a logged warning.

## R-6 — Tests

- **R-6.1** All transport stubbed (no live Fortuna in CI): per-failure-mode
  graceful-absence tests stay green.
- **R-6.2** New: concurrency test (R-1.1), actionable-threshold tests
  (R-2.2/R-2.3), auto post-generate gating test (R-4.2: toggle off, repeat
  prompt, and happy path).
- **R-6.3** Existing suites stay green; no behavior change to generation,
  review, or to-builder paths.

## Acceptance

- Suites green including the new concurrency/threshold/auto tests.
- V-1 recorded in this file (VRAM numbers, both models loaded).
- Live check (2026-11-19, Fortuna up at 127.0.0.1:8009 via the recreated
  router — it *was* stale, recreated from the current template):
  second-opinion endpoint returned rendered verdicts —
  `plausibility: plausible p=0.886 actionable=True`, `no_windows: true
  p=0.519 informational` (below threshold) — in **0.282 s** round trip.
  Auto post-generate + toolbar button: live page check pending on Bill's
  next session (the gating is browser-side, covered by the reload
  workflow).
