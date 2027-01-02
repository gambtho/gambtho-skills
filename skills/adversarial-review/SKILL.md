---
name: adversarial-review
description: Use when asked for an adversarial code review of a PR or diff, to try to break a change's claims, or to investigate counterexamples involving failures, retries, concurrency, upgrades or misuse, including whether the change carries code or names it does not need.
---

# Adversarial Review — Independent Attackers

Judge fit first, then try to break the change. Zero findings is valid.
Standalone and explicitly requested only; return a report and stop.

**Input:** `[PR URL | OWNER/REPO#N | diff-path | design-path] [--focus text] [--model provider/model] [--design-red-team]`.
Example: `/adversarial-review https://github.com/example/service/pull/42 --focus "retry after lost response"`.
A design target is accepted only when `--design-red-team` explicitly opts in. Pin a design plus its source repositories; the pinned design plus its source repositories are the shared review input, so both reviewers inspect the same bytes.
Use the `adversarial-review` prompt wrapper or `/skill:adversarial-review` directly.

## Scope and neighboring workflows

Use `second-opinion-core` for the ordinary spec/plan review. A design target reaches
this skill only through the explicitly requested `--design-red-team` trial, whose
report returns to `second-opinion-core` for author synthesis; this does not make the
two-reviewer attack a default. Use `blindspot-pass` for discovery before
implementation, and `pr-closeout` for finalization, fixes, CI, threads and readiness.
Read its shared project-review contract's Review evidence section for profile provenance and identities.
This requested two-reviewer attack is one review phase, not an automatic extra gate.
Reuse matching prior coverage; retain repository-required reviews. Never edit profiles.

## Resolve and pin

1. Resolve an explicit target, or the PR/diff clearly identified in the conversation. Ask if ambiguous; never select an unnamed commit or design revision to review without confirmation.
2. For a design, record the design identity and each repository head/content identity. Review those pinned inputs; later source changes make the result stale.
3. For a PR, query metadata first: verified base repository, base/head SHAs and changed files; obtain source in an isolated detached checkout. Never alter another session's checkout.
4. For a diff, identify its repository, comparison base, applied content and working-content identity. Read actual callers/consumers, not just hunks. When context is unavailable, state the limited scope; do not invent source or infer complete coverage.
5. Read applicable repository instructions and cumulative profiles per the shared contract. Separate approved requirements from author claims; respect documented trusted boundaries. State the time budget/focus before dispatch; use the user's cap when given.

## Select two isolated reviewers

Run both reviewers with the program in the shared
[review-model routing contract](../../references/review-model-routing.md). It picks each
route, runs it read-only and records the model that answered. Do not choose models or
dispatch subagents for either reviewer, and do not simulate independent reviewers in one
conversation.

Record the current session and substantive author models and families. MAI is its own
family, distinct from GPT, Claude, Gemini and Grok. If a family needed for selection is
unknown, return `INCOMPLETE`; don't guess.

- **A** must differ from the current session model. Use the substantive author's
  family as `--author-family` and the current model's as `--exclude-family` if they
  differ. Pass an explicit `--model` only for A; if it conflicts with the current
  family or policy, report incomplete coverage.
- **B** must differ from the family in A's completed record. Use the substantive
  author's family as `--author-family` and A's as `--exclude-family`.

Use `resolve` before dispatch to check whether selection outside both families is
possible. If only the mandatory exclusion is possible on a PR or diff, pass that
family as `--author-family` for the run and disclose the actual author, the exclusion
used and any family overlap in the report.

For a design red-team review, separation from the author is mandatory for both. Keep
route order; express each reviewer's focus in the request, not in model selection.

Write a separate private request for each reviewer. Verify both actual resolved models and
required family separation: both records must have `model_observed: true`. A Codex record
names the requested model, not the model that answered. A nonzero result is final: return
`INCOMPLETE` with any limited evidence. Do the same if either model was not observed; do not
substitute another reviewer.

A covers whole-change behavioral claims and seams. B independently attacks the highest-risk boundary you name before dispatch; it is not another full maintainability pass.
Give both the pinned repository/content, instructions, approved scope, focus, budget and mandate
below. Read the shared framing linked in the mandate and include its text in both requests so
neither reviewer needs to locate the installed package. Give the context it calls for and ask
about fit before listing attack areas as “also consider”. Do not send author verdicts, prior
findings or sibling conclusions during their initial search.

## Reviewer mandate

- Lead with the [shared review framing](../../references/review-framing.md). If the verdict is `RETHINK`, return the fit paragraph without running the attacks below.
- If fit holds, read code/callers/formats and write initial invariants/hypotheses before author reports or prior reviews. Then compare PR/documentation claims and approved decisions; try to make each important promise false.
- Trace input → authority/state transition → observable effect, including unchanged consumers and alternate entries. Attack cancellation/commit windows, retry/restart/uncertain outcomes, competing actors with barriers, supported upgrades/old writers and valid workflows repeated/reordered/misused by a user or agent.
- For a foundation, exercise its current API and a concrete planned consumer sequence. Missing later integration is not a defect, and a component need not re-check what a documented trusted boundary already verified.
- Use minimal local reproductions, focused failing tests, fault injection, properties/models or differential comparisons where useful. Compare only promised-equivalent behavior. Assert exact state and forbidden-effect counts, not merely an error; verify test selectors selected real tests.
- Work report-only. Keep the reviewed checkout unchanged; probes/mutations belong in separate disposable scratch/overlays. Do not fix source, commit, push, post, install dependencies, change profiles, or perform live/provider actions without separate authority. Tests must stay within the session's permissions.
- Every finding needs a violated claim/source, reachable preconditions, exact sequence, expected/observed effect, head-relative file:line and impact/severity separate from confidence. Provide a reproduction/test command and result, **or** a complete file:line control/data-flow argument labeled static-only.
- Try to disprove candidates against guards, actual callers, approved exclusions and base behavior. Separate pre-existing issues, duplicates, test gaps and unsupported inputs. A surviving mutant alone is not a product bug. Unproved suspicions are open questions, not confirmed blockers.
- Return ranked candidates, a ledger of attempted/disproved attacks with evidence and limits, exact checks, NOT RUN items and resolved model. Never invent attempts or require a bug quota. Report unneeded code, excess size and misleading names as findings too: what the change doesn't need, what it costs (more paths to break, more to review) and the smaller version. Rank them by impact beside behavioral findings.

## Validate and report

The lead verifies/reproduces candidates against pinned content, challenges false positives and deduplicates; model agreement is not proof. Retain reviewer disagreements and explain dispositions. For a design red-team, tag each deduplicated candidate `CONSENSUS`, `A-ONLY` or `B-ONLY`; agreement is a reporting fact, not evidence by itself. Do not silently rewrite an independent finding as if the reviewer agreed.
Recheck PR head and relevant content/profile identities at handoff. If they changed, report the reviewed revision and stale/affected scope; do not claim readiness for new bytes.
If the lead verifies a fit failure, return `RETHINK` and the fit paragraph rather than the
attack ledger. Keep reviewed identities and any reviewer disagreement. Otherwise return
this report. Neither form starts a fix loop or publication.

```text
VERDICT: COUNTEREXAMPLE FOUND | NO CONFIRMED COUNTEREXAMPLE | INCOMPLETE
FIT: answers to the shared framing questions
SUMMARY: <=5 lines: target/base/head/content, actual reviewer models, impact/recommendation, limits
FINDINGS: ranked; violated claim, preconditions, file:line, evidence/result, severity/confidence
ATTACKS: attempted | disproved | not run; method, evidence, scope limits (no invented entries)
DISPOSITIONS: accepted/rejected/duplicate/open; reason and reviewer disagreement
VERIFICATION: exact commands/results, identity/profile provenance, skipped scope
NEXT: one batched owner instruction, or none
```

INCOMPLETE takes precedence when required independence or material coverage is missing; still list any confirmed findings. Skipping attacks because fit failed does not by itself make coverage incomplete.
NO CONFIRMED COUNTEREXAMPLE means none in the exercised scope, not safe-to-merge or end-to-end qualification.
The verdict is about behavior. Unneeded code, excess size and misleading names are listed under FINDINGS with either verdict and do not by themselves make it COUNTEREXAMPLE FOUND.
