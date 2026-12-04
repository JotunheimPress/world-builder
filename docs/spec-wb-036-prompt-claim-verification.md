# WB-036 Spec — Prompt-claim verification

Design: `design-wb-036-prompt-claim-verification.md` (owner-approved
2026-12-04). Amends WB-027/WB-029 (D-6): runtime-derived claims via a
constrained grammar — free-form generated questions remain forbidden.

## R-1 — Claim extraction (separate, independent call)

- **R-1.1** — Extraction is its own GBNF'd request to the main KoboldCPP
  model; its input is the raw user prompt plus taxonomy instructions. It
  MUST NOT read or depend on the generated scene, and the scene MUST NOT
  carry a claims field (no self-grading).
- **R-1.2** — The extraction grammar is hand-written (~15 rules) and
  bound to the claim models by a unit test that mechanically compares the
  static grammar text against the Pydantic models (WB-008 discipline).
- **R-1.3** — Emitted claims are Pydantic-validated; unknown claim types
  or malformed claims are dropped with a warning, never fatal.
- **R-1.4** — Extraction failure/timeout/unreachable backend ⇒ zero
  claims + a note; generation proceeds exactly as today.

## R-2 — Claim taxonomy (closed, frozen)

- **R-2.1** — Exactly these types in v1: `presence`, `count`,
  `wall_placement`, `corner_placement`, `center_containment`,
  `relative_to`, `size_tolerance`, `absence`. The set is frozen by a unit
  test; adding a type is a spec change.
- **R-2.2** — Each claim carries: type, the subject kind/name, optional
  wall/corner/surface reference, count or tolerance where applicable, and
  the verbatim prompt fragment it came from (for repair feedback text).

## R-3 — Deterministic geometry checkers

- **R-3.1** — `wall_placement`, `corner_placement`, `center_containment`,
  `relative_to`, `size_tolerance`, and numeric `count`/`absence` checks
  resolve against the resolved scene (R-1.9 transforms applied) in plain
  Python — no LLM in the loop.
- **R-3.2** — Tolerances are constants (e.g. center_containment = subject
  within the referenced surface's bounds; size_tolerance = ±20% per axis
  unless the claim says otherwise) and live in one module, test-pinned.
- **R-3.3** — Each checker is unit-tested with a passing and a failing
  scene fixture.

## R-4 — Fortuna semantic checks

- **R-4.1** — Semantic claims (loose `presence`, kind-fidelity) render as
  fixed per-type question templates over the existing facts renderer.
  Templates are code constants; no runtime string assembly beyond slot
  filling.
- **R-4.2** — Subject gating as in WB-029: never ask about an object the
  scene lacks when the claim is about its properties; presence claims are
  the question.
- **R-4.3** — Verdicts use the existing threshold (0.75 default) and the
  existing graceful-skip contract (R-1.4 applies to the whole battery).

## R-5 — Extras check (anti-hallucination)

- **R-5.1** — One derived question per run: which scene objects are not
  implied by the prompt? Answered by Fortuna over the object inventory
  (Loose) and enforced via repair (Strict).
- **R-5.2** — Loose: results surface as review notes only.
- **R-5.3** — Strict: extras become targeted repair input
  ("remove what the prompt doesn't imply"); leftovers after repair
  surface as warnings; NEVER auto-deleted post-repair.

## R-6 — Repair feeding

- **R-6.1** — Failed checks render as targeted repair instructions
  including the verbatim prompt fragment (R-2.2) and the observed state.
- **R-6.2** — They feed the existing single repair round (V-4); the
  repair budget does not grow because of WB-036.
- **R-6.3** — Post-repair leftovers surface as review notes/warnings on
  the Scene/Plan screens (existing WB-029 note plumbing).

## R-7 — Strict/Loose toggle

- **R-7.1** — Scene-page control, default **Loose**; travels in the
  generation payload (adjacent to `project_title`, not in the scene
  schema).
- **R-7.2** — In v1 the toggle only changes R-5 behavior; other claim
  types warn identically in both modes.

## R-8 — Performance envelope

- **R-8.1** — Extraction adds ≤ ~5 s typical (queued on the backend);
  verification beyond extraction adds ≤ ~2 s wall-clock (Fortuna battery
  at ~0.4 s/question, batched).
- **R-8.2** — All WB-036 work is skippable per the graceful contract;
  with Fortuna and extraction unavailable, generation time and output are
  indistinguishable from today.

## Acceptance criteria

- **A-1** — Offline unit tests: grammar binding (R-1.2), taxonomy freeze
  (R-2.1), per-type checker pass/fail fixtures (R-3.3), graceful
  degradation (R-1.4/R-4.3/R-8.2), toggle behavior (R-7).
- **A-2** — Live: re-running the Wizard's Study prompt flags the missing
  tapestry and absent wine bottle/book; Loose lists the hallucinated
  extras without removing them; Strict feeds them to repair; a ~20x20
  prompt yields a size_tolerance finding; stopping Fortuna mid-flow
  changes nothing but the notes.

## Out of scope / follow-ons

Layout-solver distribution invariants (separate spec), catalog coverage
(stove/brazier kinds), exact-count Strict enforcement, claim confidence
tuning, second-model extraction routing, multi-room claims (WB-016).
