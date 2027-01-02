---
name: cold-read
description: Tests whether a fresh reader understands a document without project context. Use when asked for a cold read or before handing over a design, plan, proposal or other document people must read. Report-only; uses a fresh reader with no tools or repository context.
---

# Cold read

Test understanding, not accuracy or style. Return a report; do not edit the document,
open a PR, post, or add a code-PR gate. This is advice, not a document grade; a person reads it first.

Input: `/cold-read FILE` plus who the intended reader is. Ask only for missing inputs.

## Before the reader runs

1. Have the author write two short answers in a separate intent file: what a person can
   do because of this document, and what it asks that reader to do. For reference text,
   explicitly say if it asks for no immediate action. Do not invent intent from the text
   silently. Historical samples may use evaluator-written intent, labeled as such.
2. Describe the audience by role and relevant knowledge only, never by the task, purpose
   or expected action (use “engineering lead”, not “lead deciding whether to approve”).
   Pin the document bytes, intent bytes, hashes and audience. Seal the intent before
   dispatch; never pass it, its filename, expected verdict or sample label to the reader.
3. Declare the first screen before dispatch: use its actual rendered boundary if known;
   otherwise use the first 200 visible prose words, excluding code blocks and link targets,
   and label this a text proxy, not a rendered-screen claim.

## Fresh reader, no tools

Run the bundled program in the [review-model routing contract](../../references/review-model-routing.md)
with `--profile cold-read`. `--prompt-file` is the input: a private file with only the
stated audience and full document. `--body-file` is the output path for the reader's
response, not the document. Use the Git worktree root for `--repo-root`, even when the
input is outside it. If there is no worktree, create an empty Git worktree with
`git init` in a private temporary directory and use that directory as `--repo-root`.
No commit or remote is needed; keep the document and intent file separate. No author
family is required: this tests the text, not the author.

The program starts a fresh Pi process outside the checkout, with no tools or project
context. Its reader prompt asks what a person can do because of the document, what the
document asks of the stated reader, and which words or sentences the reader had to guess
at. A nonzero result is INCOMPLETE; only use the response and `REVIEW_MODEL_RECORD`
after a successful run.
Validate that the response contains answers 1, 2, and 3. Answer 3 must state “none”
or provide an exact quote, explanation, and specific suggested fix for every guessed
passage. Any missing required section or field means INCOMPLETE: stop before intent
comparison and do not report the response as complete.
If isolation or an eligible route is unavailable, report INCOMPLETE rather than
substituting a subagent or weakening permissions. Only use the user's already-authorized model service;
never upload private documents to an additional analysis service.

## Compare after the answer

Keep the reader's answer unchanged. Compare answers 1 and 2 against the sealed intent:
mark each MATCH, MISMATCH or UNCERTAIN, with the expected and actual meaning. Do not
let a fluent summary stand in for the requested action. The author judges correctness;
if unavailable, label your comparison provisional rather than claiming author approval.
Locate each quote in the pinned document; an inexact or unlocatable quote makes that
part UNCERTAIN. Recheck both input hashes; changed inputs need a new run, not reused evidence.

Report the intent comparisons and every guessed passage as advice, not PASS/FAIL.
First-screen confusion is useful context, not an automatic failure. Include the reader's
suggested fix for each guess; do not apply it or adjust intent after seeing the answer.
After a rewrite, keep the old result and run fresh.

Report: advisory summary (or INCOMPLETE for missing evidence); document/intent hashes and
first-screen boundary; audience; actual reader model from the record; isolation evidence;
both intent comparisons; exact guesses, their suggested fixes and whether they start in
the first screen; limitations; and the untouched reader answer or its local location.
No document edits or publication. This does not check factual accuracy or replace a human reader.
