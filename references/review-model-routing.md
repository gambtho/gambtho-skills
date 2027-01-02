# Review model routing

Every review that claims a different model family runs through one program in this
package: `skills/lane-coordinator/scripts/review-model`. Paths here are relative to the
gambtho-skills package root: Pi prints it in `pi list`; in Claude Code it is the
installed plugin's root. The program picks the reviewer, runs it read-only, checks which
model answered and writes a record. Do not pick a model, dispatch a subagent or call a
reviewer CLI yourself for such a review.

## Run a review

```sh
<package>/skills/lane-coordinator/scripts/review-model run \
  --repo-root <root> --author-family <family> \
  --prompt-file <private-prompt> --body-file <private-body>
```

`--prompt-file` is the input: put the full review request and the document or diff in it.
`--body-file` is the output path where the program writes the review, not the material to review.
`--repo-root` names the Git worktree root, even if the material is stored elsewhere.
Use a fresh private body path for each run; do not share it with another process.

- **Exit 0:** the review is complete. The last line of stdout is
  `REVIEW_MODEL_RECORD=<json>`.
- **Exit 70:** the review is incomplete. Stderr gives the reason. Ignore both the output
  path and any record printed during an interrupted or failed publication.
- **Exit 2:** the arguments, the repository policy or the route file are wrong.

A nonzero result is final. Report incomplete review coverage; do not start another
reviewer, a subagent or a same-family substitute in its place.

Options:

- `--model <model>` runs only a configured model or the exact gateway review grant.
  It is refused if the route is not allowed by the current mode or its family is excluded.
- For `--profile review`, `--exclude-family <family>` removes one more family and can be
  repeated. Use it for a second reviewer that must differ from the first.
- `--profile cold-read` runs the [cold-read](../skills/cold-read/SKILL.md) reader: Pi
  with no tools, outside the repository. It needs no `--author-family` and does not
  filter routes by family, including `--exclude-family`.
- `resolve`, with the same selection options, prints the eligible routes in order without
  running one.

## Author

The author is the model that wrote the substantive work under review. It is not the
model running the session that asks for the review, unless that is the same one. Give
its family (`claude`, `gpt`, `mai`, `gemini`, `grok` or `human`). For mixed-model work,
the maintainer names the family responsible for the substantive changes. If a review
requires an author and the family is unknown, report `INCOMPLETE`; do not guess.

MAI is its own family, distinct from GPT, Claude, Gemini and Grok. A shared provider or
API transport does not make two models the same family, and Sol and Astra are both GPT.

## Repository mode

`.review-model.json` at the repository root holds exactly one property:

```json
{"mode":"open-source"}
```

or `{"mode":"microsoft"}`. Without the file the mode is `microsoft`. Invalid JSON,
another property or another value is an error.

The program reads the file from the merge-base with the fetched default branch, not from
the working tree, so a feature branch cannot switch on personal CLIs. With no fetched
default-branch ref or no merge base, the mode is `microsoft`. `--mode` can check this
mode but cannot change it.

## Routes

[review-models.json](../skills/lane-coordinator/scripts/review-models.json) is the one
place the routes and model IDs are written. The program tries them in order, after
removing every route in an excluded family:

- `open-source`: Claude Opus through the `claude` CLI, GPT Sol through the `codex` CLI,
  then the `microsoft` list.
- `microsoft`: GPT Sol, GPT Astra, then MAI-Code through Pi and GitHub Copilot. The
  `claude` and `codex` CLIs never run in this mode.

In a Lanes gateway lane the only route is the one review model the lane was granted.
That grant does not allow a cold read or fallback to worker credentials.

Pi's review tools (`read`, `grep`, `find`, `ls`) are read-only, not confined to the worktree.
The repository boundary in the prompt is guidance, not an access control. Use tool-enabled
Pi only in an execution environment where the reviewer may read every file accessible to
those tools. If the material is untrusted and the environment exposes unrelated private
files or credentials, use an already-confined environment or report the review incomplete.

It moves to the next route only when a CLI is not installed, or when the route's final
structured result says the model is unavailable, capped, rate-limited or not signed in.
Anything else stops the review: cancellation, a permission or sandbox denial, malformed
output, a timeout, a signal, or an answer from another provider or model. Text in a
review body or in stderr never causes a fallback.

## The record

Pi and Claude must report the exact selected model; Pi must also report the exact
provider. On success, `model` names that model and `model_observed` is true. Codex does
not report effective identity, so its record names the requested model with
`model_observed` false.

Report the record's `mode`, `route`, `model` and `model_observed` wherever the review is
cited. For incomplete coverage report only a bounded reason, such as
`unknown-author`, `no-eligible-route`, `authentication-absent`, `usage-cap`, `unavailable`,
`model-mismatch`, `cancelled`, `signal-terminated` or `unknown-failure`. After multiple
availability failures, use the last eligible route's reason if known. Keep prompts,
review bodies, diagnostics, credentials and local paths out of published output.

## Lane scripts

`claude-review.sh <prompt-file> <out-prefix>`, `codex-review.sh <prompt-file> <out-prefix>`
and `pi-review.sh <author-family> <prompt-file> <out-prefix>`, beside the program, run it
for a lane and name the output files. Run them from inside the worktree under review. The first two assume a GPT and a Claude author;
`REVIEW_MODEL_AUTHOR_FAMILY` overrides that. The wrappers return the program's `0`,
`2` or `70`, not raw provider exit codes.

Use a fresh prefix in a private, writable directory and never share it across runs.
The wrapper removes any prior `.md`, `.model`, `.stderr` and `.exit` before dispatch;
a cleanup failure returns nonzero and can leave old files behind. Check the current
wrapper process exit first. If it is nonzero or unknown, don't use its files as review
evidence, even if `.exit` says `0`. On process exit 0, require `.exit` containing `0`
and a current `.model` record before using `.md`. `.stderr` may contain diagnostics,
not review evidence.
