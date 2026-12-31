---
name: adversarial-review
description: Use when asked for an adversarial code review of a PR or diff, to try to break a change's claims, or to investigate counterexamples involving failures, retries, concurrency, upgrades or misuse, including whether the change carries code or names it does not need.
---

# Adversarial Review — Independent Pi Attackers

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

Apply the shared [review-model routing contract](../../references/review-model-routing.md)
before choosing either reviewer. Prefer the installed `${DOTFILES:-$HOME/.dotfiles}/libexec/review-model`;
when unavailable, follow its exact ordered table and Pi-role fallback. Microsoft mode
never reaches personal Claude or Codex CLIs. Record the helper record or resolved route,
including the actually used model and `model_observed`.

Record current provider/model and known author model. Reviewer A must use a different model family from the current model; prefer a family different from the author too.
MAI is its own family, distinct from GPT, Claude, Gemini and Grok; a shared provider or API transport does not make models same-family. If the current model's family is unknown, return INCOMPLETE rather than guessing.
For A, enforce separation from the **current session model's family** before applying the
substantive author's preference. Call the helper's `resolve` step with the current family
as its exclusion, then remove routes in the substantive author's family when another
eligible route remains. Select the first remaining route and execute that route exactly:
set `REVIEW_MODEL_SELECTED_MODEL` to its provider/model and use the corresponding package
script for Claude/Codex or `pi-review.sh` for Copilot. A role-based Pi fallback must pass the
same exact model override. Do not call helper `run` on its default list, because it cannot
apply both filters. Without the helper, perform the same
candidate filtering explicitly. An explicit `--model` similarly bypasses default helper
selection, but must pass the same mode, current-family and identity checks. These are configured roles, not proof of their models. Do not
silently substitute a same-family reviewer.

An explicit `--model` selects A: set `REVIEW_MODEL_SELECTED_MODEL` and
`REVIEW_MODEL_EXPLICIT_MODEL=1`, bypass helper route selection, and run that exact
mode-eligible provider/model with the same family, current-model and identity checks.
Pass the override only when supplied. If it is same-family or cannot resolve, report the
conflict rather than silently falling back.
Resolve A's actual model before selecting B. Reviewer B must use a different model family
from A's resolved family. Use helper `resolve` with A's family as the exclusion, then
execute that selected route exactly; or apply the same ordered fallback without the helper. Keep the route order above; do not prefer `deep` or `inspector` based on the risk theme.
Express the failure/concurrency/state or consumer/representation risk in B's attack brief
while retaining the ordered model selection. If the selected model is A's family, move to
the next eligible route.
Verify **both actual resolved models** in their tool receipts before accepting coverage: A's family must differ from the current model's, and B's family must differ from A's. Before dispatch, filter configured candidates that are known to be wrong; after dispatch, an actual provider/model mismatch is terminal receipt integrity failure and returns `INCOMPLETE` rather than advancing to another reviewer. If no eligible different-family reviewer is available, or tools/models/context are unavailable, return `INCOMPLETE` with any limited evidence and do not claim complete coverage; do not simulate independent reviewers in one conversation.

The helper's `resolve` records identify exact A/B selections; a completed exact route is the
review. For an automatically selected exact route, missing executable (`127`) or positively
classified availability (`75`) advances to the next eligible candidate and reapplies both
filters, whether the helper provided the selection or not. Other nonzero results stop. If
the user explicitly supplied `--model`, every nonzero result is terminal. Dispatch sibling
`subagent` calls only for eligible Pi-role reviewers still due, with
`run_in_background: true`, `inherit_context: false`,
self-contained prompts and 3–5 word descriptions. Record IDs; collect with
`get_subagent_result` without tight polling.
A covers whole-change behavioral claims and seams. B independently attacks the highest-risk boundary you name before dispatch; it is not another full maintainability pass.
Give both the pinned repository/content, instructions, approved scope, focus, budget and mandate
below. Read the shared framing linked in the mandate and include its text in both prompts so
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
