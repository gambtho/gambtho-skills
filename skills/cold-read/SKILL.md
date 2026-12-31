---
name: cold-read
description: Tests whether a fresh reader understands a document without project context. Use when asked for a cold read or before handing over a design, plan, proposal or other document people must read. Report-only; the reader is a model with no tools or repository context.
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
3. Record a hash of the document and of the intent file. Never pass the intent, its
   filename, an expected verdict or a sample label to the reader.
4. Declare the first screen: its actual rendered boundary if known; otherwise the first
   200 visible prose words, excluding code blocks and link targets, labeled as a text
   proxy and not a rendered-screen claim.

## Fresh reader, no tools

Write the audience description and the full document text to a private file. Run the
program in the shared [review-model routing contract](../../references/review-model-routing.md)
with `--profile cold-read`. `--prompt-file` is the input: that private file.
`--body-file` is the output path for the reader's response, not the document.

The program starts a new Pi process outside every checkout with no tools, extensions,
skills or context files, and gives it a fixed reader prompt that asks three questions:
what a person can do because of the document, what it asks of the stated reader, and
which words or sentences the reader had to guess at, each with an exact quote, what was
unclear and a suggested fix. It refuses a run that used a tool or did not finish. The
reader may be any model family: this tests the text, not the author's reasoning.

A nonzero result means INCOMPLETE. Do not substitute a subagent, a reader with project
context or another service; a private document goes only to the model service the user
already uses. On exit 0, check that the response answers all three questions and that
answer 3 says “none” or gives a quote, an explanation and a fix for every guessed
passage. A missing part means INCOMPLETE: stop before the intent comparison.

## Compare after the answer

Keep the reader's answer unchanged. Compare answers 1 and 2 against the intent file:
mark each MATCH, MISMATCH or UNCERTAIN, with the expected and actual meaning. Do not
let a fluent summary stand in for the requested action. The author judges correctness;
if unavailable, label your comparison provisional rather than claiming author approval.
Locate each quote in the document; an inexact or unlocatable quote makes that part
UNCERTAIN. Recheck both hashes; changed inputs need a new run, not reused evidence.

Report the intent comparisons and every guessed passage as advice, not PASS/FAIL.
First-screen confusion is useful context, not an automatic failure. Include the reader's
suggested fix for each guess; do not apply it or adjust intent after seeing the answer.
After a rewrite, keep the old result and run fresh.

Report: advisory summary (or INCOMPLETE for missing evidence); document and intent hashes
and first-screen boundary; audience; the actual reader model from the program's record;
both intent comparisons; exact guesses, their suggested fixes and whether they start in
the first screen; limitations; and the untouched reader answer or its local location.
No document edits or publication. This does not check factual accuracy or replace a human reader.
