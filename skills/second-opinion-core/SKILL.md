---
name: second-opinion-core
description: Get an independent review of a spec or implementation plan from a model in a different family, verified against the actual repository. Run proactively after writing or substantially revising a non-trivial spec or implementation plan, before implementation begins. Also use for explicit second-opinion, design-review, or plan-review requests.
---

# Second Opinion — Independent Pi Review

Review a design document or implementation plan against the actual repository using one isolated subagent running a different model.

**Invocation input:** Interpret text supplied with the skill invocation or the user's surrounding request: `[path] [--with-spec | --with-plan] [--model provider/model] [--design-red-team]`. Use the `/second-opinion` prompt wrapper for normal invocation, or `/skill:second-opinion-core` to load the skill directly. The red-team flag is off by default and is only for a design the prompt or human explicitly opts into.

## Workflow modes

- **Automatic workflow mode:** when a non-trivial spec or implementation plan was just written or substantially revised in this session, run this review before implementation begins. After a spec, review the spec alone. After a plan, review it paired with its source spec whenever one is identifiable — written in this session, or referenced by the plan, even from an earlier session; review a plan alone only when no source spec can be found. Review each document revision automatically at most once; a revision made after a `REVISE` or `RETHINK` verdict is a new revision and gets one automatic review. Otherwise rerun only on user request.
  - On `SHIP` with no Blocking findings, summarize the review and continue the workflow.
  - On `REVISE`, `RETHINK`, or any Blocking finding, present the review and pause for the user to choose which findings to fold in before implementation.
  - Exception: when trusted project or prompt authority explicitly delegates plan corrections within an already-approved design, apply the in-scope findings you agree with, explain each rejection, and continue. A finding that would change the design, scope or authority still pauses.
- **Standalone mode:** when the user asks only for a review, return the report and stop.

## Resolve the target

1. Use an explicit path from the invocation input when provided.
2. Otherwise use the document most recently written, edited, or discussed in this session.
3. Only if the session provides no target, choose the newest document under `docs/superpowers/specs/` or `docs/superpowers/plans/` and clearly label that choice as a guess.
4. Stop with usage guidance if no document can be identified.

Review one document by default. Pair a spec and plan only when two paths, `--with-spec` / `--with-plan`, or automatic plan review with an identified source spec supplies both. Verify every selected path exists and is readable. Documents may live outside the repository tree, because workflow artifacts are kept out of version control; the repository root is what the reviewer verifies claims against.

## Select an independent model

Use the shared [review-model routing contract](../../references/review-model-routing.md).
Prefer `${DOTFILES:-$HOME/.dotfiles}/libexec/review-model` when it is executable: write
the review request privately, pass the author/current family, and run the first eligible
route with fallback handled by the helper. If it is unavailable, apply the contract's
identical ordered table and Pi-role fallback. A Microsoft repository never reaches
personal Claude or Codex CLIs. `--prompt-file` is the input: include the full material
being reviewed. `--body-file` is the output path for the review, not the material.

MAI is its own family, distinct from GPT, Claude, Gemini and Grok; a shared provider or API transport does not make models same-family. If the current model's family is unknown, report the conflict rather than guessing.

Use the model supplied by `--model` when present, but do not ask the helper to select a
default route: set `REVIEW_MODEL_SELECTED_MODEL` and `REVIEW_MODEL_EXPLICIT_MODEL=1`, then
run that exact mode-eligible provider/model with the same family and identity checks. If it is same-family or cannot resolve, report the
conflict rather than silently falling back. Without an override, let the installed helper
run the first eligible route from the shared ordered list and return its
`REVIEW_MODEL_RECORD`.

When the helper is unavailable, first read the effective mode and apply that same list.
In Pi-only fallback, the eligible Copilot routes are `subagent_type: inspector` for
GPT-6.1 Sol, then `subagent_type: deep` for GPT-6 Astra, then `subagent_type: review`
for MAI-Code-2, skipping the author's family. In `open-source` mode only, a Claude author
tries `codex-review.sh` before those Pi roles; a GPT author first tries
`claude-review.sh`, then skips same-family GPT routes and reaches MAI `review`; a MAI
author tries Opus, then Codex/GPT routes. In `microsoft` mode, do not call either
personal CLI script.

State the target document, repository root, current model, selected route or
`subagent_type`, and reviewer model before dispatching. Verify the actual resolved model
in the helper record, process JSON, or tool receipt before accepting the review: its family
must differ from the current model's. If resolution is unavailable or mismatched, report
incomplete independence; do not silently substitute a same-family reviewer.

## Dispatch

If an explicit `--model` was supplied, run only that exact mode-eligible route and apply
the identity checks; do not invoke helper default selection. Otherwise, if the helper is
executable, run it and treat its result as terminal: a complete verified record is the
review; any nonzero result is incomplete or blocked, not permission to start a replacement
subagent. If the helper is absent, consume a successful helper-absent CLI route
and verify its model record. Missing-executable (`127`) advances to the next route; any other
nonzero route result stops. Otherwise, when the next eligible route is a Pi role, issue one foreground `subagent` call with a
self-contained `prompt`, a 3–5 word `description` such as `Review implementation plan`, and
the selected `subagent_type`; pass an explicit `model` only when `--model` was supplied.
For every route, give the reviewer the repository root, selected document paths and repository
instructions. Read the shared [review framing](../../references/review-framing.md) and include
its text in the dispatched prompt so the reviewer needn't locate the installed package.
Provide the context it calls for and ask its open fit questions before the checks below.

- Act only as a reviewer; do not modify files.
- Read the documents and repository code needed to verify claims. Lead with fit under the shared framing; on `RETHINK`, stop there.
- If fit holds, also consider the checks below. For a spec, check requirements, architecture, ownership, data lifecycle, compatibility, security, failure modes, observability, and contradictions with existing code.
- For a plan, check ordering, hidden dependencies, intermediate breakage, concrete verification, claimed existing paths/symbols, missing migration or cleanup steps, and blast radius.
- For a paired review, additionally map uncovered requirements, unsupported scope, and contradictions between spec and plan.
- Do not report proposed-to-be-created files as missing.
- Prefer a few evidence-backed findings over speculation and cite `file:line` for claims about existing code.

On `RETHINK`, give the verdict and one paragraph on fit, with no detailed findings.
Otherwise require this output:

```text
VERDICT: SHIP | REVISE

FIT: answers to the shared framing questions

FINDINGS:
- [Blocking|HIGH] document:section — finding
- [Concern|MEDIUM] document:section — finding
- [Nit|LOW] document:section — finding

COVERAGE GAPS:  # paired review only
- requirement or plan step — gap

SUMMARY:
3–5 sentences
```

If the subagent cannot read the repository or document, report the failure and draw no design conclusion.

## Opt-in design red-team

When `--design-red-team` is present, reuse the existing two-reviewer dispatch in `adversarial-review` instead of inventing another. Pin the design and its source
repositories/content, then ask for two isolated reviewers in parallel. A is
separate from the author family; B is separate from A. Sol and Astra are the same GPT family, so they cannot form the pair. A Pi lane can use the reachable GPT and
MAI routes; verify the resolved receipts and fail closed if either family is
unknown or the pair is not independent. Findings are tagged `CONSENSUS`, `A-ONLY`
or `B-ONLY` and retain their source evidence. Map the branch report into the
automatic workflow without relabeling it: `RETHINK` and `COUNTEREXAMPLE FOUND` follow the pause
rules for `REVISE`/`RETHINK`, preserving each finding and disposition; `NO
CONFIRMED COUNTEREXAMPLE` permits synthesis as a no-blocking-finding review only
within the exercised scope. `INCOMPLETE takes precedence` over either result and
blocks continuation until independence or material coverage exists. This is a
trial-only, opt-in mode; the normal path remains one isolated review.

## Report

Present the independent review without silently rewriting its findings. Then add
a short, clearly separated **My take** section explaining agreements,
disagreements, and false positives using the current session context.

### Post-review synthesis

In automatic workflow mode, after review and before a plan or revised design is final, the authoring model adds
one short section (by the authoring model; no new review call):

- **Simpler design?** Could fewer parts, states, commands, flags, files or moving pieces, or reuse of something existing, give the same user functionality? Name
  the simpler alternative considered and why it was or was not chosen.
- **Invariant over patches:** For each serious finding, choose `simplify the design or invariant`, `local guard`, or `reject`. Cite source evidence for disputed
  claims. A local fix is valid when the invariant is sound; do not redesign by
  reflex.

Show this synthesis in the final design or plan so a later reader can trace the
review disposition. Do not edit source code. Offer to fold selected findings into
the reviewed spec or plan; apply only findings the user explicitly accepts, or,
under the delegated exception above, the in-scope corrections you agree with.
Standalone mode returns findings only; the caller decides whether and how to synthesize them.
