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

- **Exit 0:** the review is complete. The last line of stdout is
  `REVIEW_MODEL_RECORD=<json>`.
- **Exit 70:** the review is incomplete. Stderr gives one line saying why. The body file
  is not written.
- **Exit 2:** the arguments, the repository policy or the route file are wrong.

A nonzero result is final. Report incomplete review coverage; do not start another
reviewer, a subagent or a same-family substitute in its place. The one exception is
`polish-core`, which may add a same-family review when no route exists; it labels that
review as not independent and still reports independent coverage as incomplete.

Options:

- `--model <model>` runs only that model: a route from the list, or any
  `github-copilot/<model>`. It is still refused when it is in an excluded family or the
  repository's mode does not allow it.
- `--exclude-family <family>` removes one more family, and can be repeated. Use it for a
  second reviewer that must differ from the first.
- `--profile cold-read` runs the [cold-read](../skills/cold-read/SKILL.md) reader: Pi
  with no tools, outside the repository. It needs no `--author-family`.
- `resolve`, with the same selection options, prints the eligible routes in order without
  running one.

## Author

The author is the model that wrote the substantive work under review. It is not the
model running the session that asks for the review, unless that is the same one. Give
its family (`claude`, `gpt`, `mai`, `gemini`, `grok` or `human`) or its model ID; a
full ID resolves by its prefix. For mixed-model work the maintainer names the family
responsible for the substantive changes. If the author is unknown, report `INCOMPLETE`;
do not guess.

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
the working tree, so a feature branch cannot switch on personal CLIs. With no default
branch ref, no merge-base, or a directory outside Git, the mode is `microsoft`.

## Routes

[review-models.json](../skills/lane-coordinator/scripts/review-models.json) is the one
place the routes and model IDs are written. The program tries them in order, after
removing every route in an excluded family:

- `open-source`: Claude Opus through the `claude` CLI, GPT Sol through the `codex` CLI,
  then the `microsoft` list.
- `microsoft`: GPT Sol, GPT Astra, then MAI-Code through Pi and GitHub Copilot. The
  `claude` and `codex` CLIs never run in this mode.

In a Lanes gateway lane the only route is the one review model the lane was granted.

It moves to the next route only when a CLI is not installed, or when the route's final
structured result says the model is unavailable, capped, rate-limited or not signed in.
Anything else stops the review: cancellation, a permission or sandbox denial, malformed
output, a timeout, a signal, or an answer from another provider or family. Text in a
review body or in stderr never causes a fallback.

## The record

The review counts only when the model that answered is in the route's family. Pi and
Claude report the model; the record's `model` is that model and `model_observed` is
true. Codex does not report one, so its record names the requested model with
`model_observed` false.

Report the record's `mode`, `route`, `model` and `model_observed` wherever the review is
cited. For an incomplete review, give the program's one-line reason. Keep the prompt, the
review body and stderr private, and leave local paths out of anything published.

## Lane scripts

`claude-review.sh <prompt-file> <out-prefix>`, `codex-review.sh <prompt-file> <out-prefix>`
and `pi-review.sh <author-family> <prompt-file> <out-prefix>`, beside the program, run it
for a lane and name the output files. The first two assume a GPT and a Claude author;
`REVIEW_MODEL_AUTHOR_FAMILY` overrides that. Each writes `<out-prefix>.stderr` and
`.exit` on every run, and `.md` (the review) and `.model` (the record) only after a
completed review.
