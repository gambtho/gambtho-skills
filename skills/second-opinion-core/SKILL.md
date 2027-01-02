---
name: second-opinion-core
description: Get an independent review of a spec or implementation plan from a model in a different family, verified against the actual repository. Run proactively after writing or substantially revising a non-trivial spec or implementation plan, before implementation begins. Also use for explicit second-opinion, design-review, or plan-review requests.
---

# Second Opinion — Independent Review

Review a design document or implementation plan against the actual repository using one isolated reviewer from a different model family than the author.

**Invocation input:** Interpret text supplied with the skill invocation or the user's surrounding request: `[path] [--with-spec | --with-plan] [--model provider/model] [--design-red-team]`. Use the `/second-opinion` prompt wrapper for normal invocation, or `/skill:second-opinion-core` to load the skill directly. The red-team flag is off by default and is only for a design the prompt or human explicitly opts into.

## Workflow modes

- **Automatic workflow mode:** when a non-trivial spec or implementation plan was just written or substantially revised in this session, run this review before implementation begins. After a spec, review the spec alone. After a plan, review it paired with its source spec whenever one is identifiable — written in this session, or referenced by the plan, even from an earlier session; review a plan alone only when no source spec can be found. Review each document revision automatically at most once; a revision made after a `REVISE` or `RETHINK` verdict is a new revision and gets one automatic review. Otherwise rerun only on user request.
  - On `SHIP` with no Blocking findings, summarize the review and continue the workflow.
  - On `REVISE`, `RETHINK`, or any Blocking finding, present the review and pause for the user to choose which findings to fold in before implementation.
  - Exception: when trusted project or prompt authority explicitly delegates plan corrections within an already-approved design, apply the in-scope findings you agree with, explain each rejection, and continue. A finding that would change the design, scope or authority still pauses. The corrected revision gets its one automatic review; if that review is still `REVISE` or `RETHINK`, pause for the user instead of correcting and reviewing again.
- **Standalone mode:** when the user asks only for a review, return the report and stop.

## Resolve the target

1. Use an explicit path from the invocation input when provided.
2. Otherwise use the document most recently written, edited, or discussed in this session.
3. Only if the session provides no target, choose the newest document under `docs/superpowers/specs/` or `docs/superpowers/plans/` and clearly label that choice as a guess.
4. Stop with usage guidance if no document can be identified.

Review one document by default. Pair a spec and plan only when two paths, `--with-spec` / `--with-plan`, or automatic plan review with an identified source spec supplies both. Verify every selected path exists and is readable. Documents may live outside the repository tree, because workflow artifacts are kept out of version control; the repository root is what the reviewer verifies claims against.

## Select an independent model

The reviewer must differ from the current model's family and the substantive author's
family (usually the same). Pass the author's family as `--author-family` and exclude
the current family with `--exclude-family` if it differs. The shared
[review-model routing contract](../../references/review-model-routing.md) says how; its
program picks the first eligible route for the repository and handles fallback itself.
Do not choose a model or dispatch a subagent for this review.

MAI is its own family, distinct from GPT, Claude, Gemini and Grok; a shared provider or API transport does not make models same-family. If either family is unknown, report the conflict rather than guessing.

Pass `--model` through only when the invocation supplied one. If that model is
same-family or cannot resolve, report the conflict rather than silently falling back.

## Dispatch

State the target document, repository root and author family before running. Write the
review request to a private file outside the repository: the shared
[review framing](../../references/review-framing.md) text, the instructions and output
format below, the repository instructions that apply, and the full text of each selected
document. `--prompt-file` is the input: the reviewer reads the repository but nothing
outside it, so a document kept elsewhere must be in this file. `--body-file` is the output
path for the review, not the material.

Run the contract's program once with that file, the repository root and the author's
family. On exit 0 the body file is the review; check the actual resolved model in the
record and state it. Any nonzero result is incomplete or blocked: report incomplete
independence, and do not start a replacement reviewer or a same-family substitute.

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

If the reviewer could not read the repository or a document, report the failure and draw no design conclusion.

## Opt-in design red-team

When `--design-red-team` is present, reuse the existing two-reviewer dispatch in `adversarial-review` instead of inventing another. Pin the design and its source
repositories/content. Verify A before selecting B. Both must differ from the author;
B must also differ from A. Sol and Astra are both GPT and cannot form the pair.
Gateway `LIMITED` is for PRs and diffs only, not design review. Verify the resolved
records; fail closed if either family is unknown or the pair is not independent. Findings are tagged `CONSENSUS`, `A-ONLY`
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
