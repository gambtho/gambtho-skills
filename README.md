# gambtho-skills

Skills and prompts for coding agents: reviewing pull requests, planning work,
writing PR text, closing out a PR, and coordinating several agent "lanes" at once.
It works as a Pi package and as a Claude Code plugin.

- **Claude Code** gets all 15 skills, named `gambtho-skills:<skill>` (for
  example `/gambtho-skills:pr-closeout`; plain `/pr-closeout` also works when no
  other skill has that name).
- **Pi** gets the same 15 skills plus 9 prompt templates (`/polish`, `/fix-pr`, …).
  The prompts dispatch Pi's named subagents, so they are Pi-only.

Each release is a Git tag. Choose a published `vX.Y.Z` tag from [Releases](https://github.com/gambtho/gambtho-skills/releases)
and replace `vX.Y.Z` in the commands below. Pin a tag rather than `main` so you
choose when to update. [CHANGELOG.md](CHANGELOG.md) lists what changed.

## Install

### Claude Code

```sh
tag=vX.Y.Z
claude plugin marketplace add "gambtho/gambtho-skills@$tag"
claude plugin install gambtho-skills@gambtho-skills --scope user
```

Restart Claude Code. `claude plugin list` shows the installed version of `gambtho-skills`.

### Pi

```sh
tag=vX.Y.Z
pi install "git:github.com/gambtho/gambtho-skills@$tag"
```

Start a new Pi session (or run `/reload`). `pi list` shows the package and the
folder it was cloned into.

## Update

A pinned tag never moves by itself. Set `new_tag` to the published tag you want
and run the commands for your harness. For Pi, set `old_tag` to the exact tag
shown for the package in `pi list`.

```sh
new_tag=vX.Y.Z

# Claude Code
claude plugin uninstall gambtho-skills@gambtho-skills
claude plugin marketplace remove gambtho-skills
claude plugin marketplace add "gambtho/gambtho-skills@$new_tag"
claude plugin install gambtho-skills@gambtho-skills --scope user

# Pi
old_tag=vX.Y.Z
pi remove "git:github.com/gambtho/gambtho-skills@$old_tag"
pi install "git:github.com/gambtho/gambtho-skills@$new_tag"
```

To uninstall without updating, run the Claude Code `uninstall` and marketplace
`remove` commands, or the `pi remove` command.

## Skills

- `adversarial-review` — counterexample-driven PR review: claims, failure paths, misuse, and code or names the change does not need.
- `blindspot-pass` — pre-implementation risk and uncertainty pass.
- `change-explainer` — reviewer-facing explanation of a completed change.
- `cli-ergonomics` — evidence-backed CLI audits and command design, with help, errors, output and scripting checks.
- `cold-read` — advisory document-understanding check using a fresh reader without project context.
- `implementation-plan` — evidence-based implementation planning.
- `improve` — holistic codebase audit with ranked findings.
- `jekyll-media-gallery` — Jekyll media-gallery workflow.
- `lane-coordinator` — coordinate lanes across harnesses and maintain project state; `lane` commands follow the developerlanes bundled coordinator, and lanes start only on explicit request.
- `overnight-improve` — iterative improvement loop using Pi Ralph tooling.
- `pr-closeout` — drive a PR to merge-ready in any repo: conflicts, CI (with flake discipline), review threads (bots answered, human replies follow project authority), project review profiles, size check.
- `polish-core` — shared diff review, maintainer checklist, project profiles, and conservative auto-fix engine.
- `pr-text` — plain-language PR bodies, review comments/replies and issues.
- `product-owner` — project-specific product strategy conversation and outcome-focused feature briefs.
- `second-opinion-core` — independent cross-model spec and plan review, backing `/second-opinion`.

## Pi prompt templates

- `/adversarial-review` — try to break a PR or diff with two isolated reviewers from different model families.
- `/cold-read` — check whether a fresh reader understands a document without project context; report only.
- `/eod` — run the lane coordinator's end-of-day routine for a project.
- `/weekly` — run the lane coordinator's weekly routine for a project.
- `/fix-pr` — collect unresolved PR feedback and failing CI, then write an implementation plan.
- `/polish` — review the diff and project-specific expectations; use `--fix` for high-confidence cleanups.
- `/polish-pr` — run the conservative polish workflow in an isolated PR worktree.
- `/review-prs` — batch-review open PRs and retain repository-specific learnings.
- `/second-opinion` — ask a different GitHub Copilot model to review a spec or plan against the repository.

Some prompts dispatch Pi subagents by name (`inspector`, `deep`, `review`, `rush`).
Your Pi setup must define those agents.

## What the skills expect

Most skills need only Git and, for PR work, `gh`. These need more, and stop or report
incomplete coverage when it is missing; they don't substitute something weaker.

| Skill | Needs |
|---|---|
| `polish-core`, `pr-closeout`, `second-opinion-core`, `adversarial-review` | A reviewer from a different model family than the author, chosen by [review-model-routing.md](references/review-model-routing.md). That is a `review-model` helper at `${DOTFILES:-$HOME/.dotfiles}/libexec/review-model` when one is installed, otherwise the bundled scripts: Pi with GitHub Copilot models, plus the `claude` and `codex` CLIs only in a repository whose `.review-model.json` says `{"mode":"open-source"}`. In Claude Code without Pi, the independent review is reported incomplete. |
| `cold-read` | The `pi` CLI, for a reader with no tools or project context. |
| `overnight-improve` | Pi only: the `pi-ralph-wiggum` extension (`ralph_start`, `ralph_done`), `/permission-system`, the worktree guard and a `using-git-worktrees` skill. |
| `implementation-plan` | For an executable plan, the `writing-plans` task format from the superpowers skills. |
| `lane-coordinator` | The developerlanes `lane` CLI, `gh` and Python 3.10 or later. |
| `pr-closeout` | `gh`, `jq` and Python 3.11 or later for the content-identity helper. |

## Project-aware polish

Every `/polish` review includes a small maintainer checklist: one change per PR,
compatibility notes, specific error assertions, behavioral docs, and stable
contracts. It also reads every existing profile in this order:

1. `.agents/review.md` in the repository
2. `~/.pi/pr-reviews/{OWNER}/{REPO}/review.md`
3. `~/.pi/pr-reviews/{OWNER}/{REPO}/learnings.md` from `/review-prs`

For fork branches, OWNER/REPO identifies the PR's base repository; without PR
metadata, `upstream` takes precedence over `origin`. Local overlays use verified
GitHub identities only; other hosts still get repository-owned profiles and the
built-in checklist. Loaded sources are printed.
One fresh read-oriented whole-change reviewer checks profiles, correctness, silent failures and relevant language/type concerns together, in both standalone polish and closeout. Extra specialists require a named risk uncovered by that review or an explicit request; repository-required review methods still take precedence. Closeout reuses matching base/scope/profile/working-content review evidence (HEAD is provenance) rather than dispatching another automatic pass.
The **Project review** report groups findings by source and checklist item;
these findings are never auto-fixed, even with `--fix`. `/polish-pr` carries them
into its deferred summary and preserves the worktree when project coverage is
incomplete rather than claiming a clean review.

Polish reports how many commits the branch is behind the default branch. If the
branch is behind and a profile requests testing against that branch, polish runs
the profile's test command (or the repository's documented suite command) on a
temporary merge in a disposable
worktree. Conflicts and test failures are reported as `branch-stale`; unavailable
refs, blocked commands, and missing test instructions are reported explicitly.
The reviewed worktree is never merged, rebased, or reset, and polish never pushes.

The shared [project-review contract](skills/pr-closeout/references/project-review-contract.md)
defines profile aliases and reusable evidence. Polish loads only its Review evidence
section. Only the coordinator reads the separate maintenance reference and writes
profiles, committing/pushing with plain Git while retaining existing private-store
sync. Closeout, standalone polish and batch reviewers return candidates; without a
coordinator they hand them to the human to designate one. Private aliases redirect
lookup without moving evidence. Tracked guidance and public posts need separate
authority. Independent P1 findings get disposition/verification records before merge;
closeout posts where authorized, otherwise supplies a draft for the human.

## Working on this repository

```sh
make check                # validation, claude plugin validate, ShellCheck, Bats, Python tests
claude --plugin-dir .     # try your working copy in Claude Code
```

For Pi, try a working copy in an isolated agent directory, because `pi -e ./`
adds to an installed copy instead of replacing it:

```sh
export PI_CODING_AGENT_DIR="$(mktemp -d)"
pi install "$PWD" && pi
```

`make check` needs bash, jq, bats, GNU parallel, ripgrep, ShellCheck, Python 3
and the `claude` CLI. See [AGENTS.md](AGENTS.md) for releases and conventions.

## License

MIT. See [LICENSE.md](LICENSE.md).
