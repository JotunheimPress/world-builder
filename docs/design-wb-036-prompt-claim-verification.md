# WB-036 Design — Prompt-claim verification (Fortuna pre-output checks)

**Status:** design note, 2026-12-04 — owner-approved direction (all three
open decisions answered in-session). Referrer discussion: owner proposal
after the Wizard's Study / Jolly Courtier placement-and-content review.

## Problem

The first two full user runs of WB-035 surfaced a class of errors that
survive the current validation pipeline because they are *faithfulness*
errors, not schema errors: the LLM hallucinated objects the prompt never
mentioned (shelf, barrel, crate, bench, sconce, mirror) while dropping
requested ones (tapestry, wine bottle, open book), mapped "wood stove" to
a wall-centered fireplace, ignored "no apparent door", and rendered the
room ~34.5 ft when the prompt asked for ~20×20. Schema validation passes
all of this — nothing today checks the scene **against the prompt**.

Separately, the layout solver has its own defect class (three braziers
stacked at one point) which is *not* an LLM faithfulness issue and is
explicitly out of scope here (see "Not covered").

## Grounding: what Fortuna already is (WB-029 slice 5)

`engine/fortuna_review.py` asks ai-stack's Fortuna — a small GGUF
(JevK5 via llama.cpp) answering typed yes/no (`noul`), choice, and score
questions about a piece of text in ~0.4 s — a small, hand-written,
subject-gated question set over compact rendered scene facts. Verdicts
surface as review notes. Contract: **graceful by design** — Fortuna
down/slow/erroring ⇒ skip, never block. Threshold-gated
(`FORTUNA_ACTION_THRESHOLD`, default 0.75). The question set is
hand-written and fixed per the WB-027 grammar discipline: *"no runtime
generation of questions or schemas."*

## Decisions (owner-approved 2026-12-04)

**D-1 — Claims are extracted by the main KoboldCPP model, in a separate
call independent of the main generation.** Never a `claims` array emitted
inside the scene JSON: a generator grading itself can silently omit the
claims it is about to fail. The extraction call reads only the user's
prompt plus the claim-taxonomy instructions. Cost: KoboldCPP processes one
completion at a time, so the call queues — ~2-4 s added to the critical
path. A second small model would buy true parallelism but costs VRAM on
the 12 GB host, a new service to keep warm, and — the sleeper issue —
worse reading of subtle phrasing ("no apparent door"); faithful reading is
the extraction task's whole job. Routing extraction to a second small
model is recorded as a follow-on latency lever, not v1. Benchmarking of
the whole toolchain under simultaneous load is deferred until all tools
run together for real user outputs.

**D-2 — A hand-written, closed claim taxonomy.** Verifiable prompt
assertions map onto a bounded set of claim types (frozen by unit test):
`presence` (an object of a described kind exists), `count` (n of a kind —
Loose warns on mismatch, Strict repair-feeds), `wall_placement` (a named
object sits on a named wall), `corner_placement`, `center_containment`
("chair in the middle of the rug"), `relative_to` (A beside/on B),
`size_tolerance` (room dims vs prompted numbers), and `absence` ("no
apparent door"). The extraction grammar cannot express claims outside
this taxonomy; free-form questions never reach Fortuna.

**D-3 — Verification splits by checkability.** Geometry claims
(`wall_placement`, `corner_placement`, `center_containment`,
`size_tolerance`, counts/positions generally) are checked by
deterministic Python over the resolved scene — instant, exact, free.
Semantic claims (loosely-phrased presence, kind fidelity like
"comfortable reading chair" vs "Table 1", and the extras question) go to
Fortuna as fixed per-type question templates over the existing facts
renderer — subject-gated as today, never free-form.

**D-4 — Repair-feeding from day one (owner decision (b)).** Failed checks
become targeted repair input for the existing single repair round (V-4):
"the prompt asked for a tapestry on the south wall; none exists" — turning
the generic repair into a directed one. Post-repair leftovers surface as
review notes through the WB-029 plumbing. Nothing blocks generation;
graceful-by-contract is unchanged.

**D-5 — Strict/Loose interpretation toggle (owner decision (c)), default
Loose.** A Scene-page control traveling in the generation payload (like
`project_title`). Loose preserves the owner-valued latitude: the extras
check ("does the scene contain anything the prompt doesn't imply?") runs
but only reports. Strict feeds extras to the repair round ("remove what
the prompt doesn't imply"); leftovers surface as warnings and are never
auto-deleted post-repair. In v1, Strict scopes to the extras question —
exact-count enforcement per claim type is a later behavior, not a toggle
side effect.

**D-6 — WB-027/WB-029 amendment required.** Runtime-derived claims are
compatible with the grammar discipline when they arrive through a
constrained extraction grammar and leave through fixed per-type question
templates — what remains forbidden is free-form generated questions. This
amends a recorded WB-029 decision and needs cross-agent review
(type:requirement issue).

## Runtime flow

    prompt -> extraction call (main model, GBNF claim grammar) -+
    prompt -> main generation (existing pipeline) ---------------+
                                                                 v
                       resolved scene <- validation + catalog
                                |
              code checkers (geometry) + Fortuna battery (semantics)
                                |
                   failures -> targeted repair round (V-4)
                                |
                leftovers -> review notes / warnings (never blocking)

## Not covered

- Layout-solver invariants (same-kind objects stacked at one point — the
  brazier bug): a deterministic solver requirement, to be specced
  separately; an LLM opinion is the wrong tool.
- Catalog coverage gaps (no wood-stove/brazier kinds force fireplace/
  torch mappings): a catalog expansion item, R-6 adjacent.
- Exact-count hard enforcement, claim confidence tuning, second-model
  extraction routing: follow-ons.

## Acceptance sketch

- Offline: extraction-grammar binding test (grammar text vs claim
  models); taxonomy-frozen test; per-type deterministic checker unit
  tests; graceful-degradation tests (no Fortuna, no extraction =>
  current behavior).
- Live (A-x): re-running the Wizard's Study prompt flags the missing
  tapestry, the absent wine bottle/book, and (in Strict) the hallucinated
  extras; a 20x20 prompt yields a size_tolerance finding; generation
  still completes when Fortuna is stopped.
