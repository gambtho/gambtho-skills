---
name: implementation-plan
description: Inspect the repository and produce a concise, evidence-based implementation plan that judges fit before details and keeps mechanical edits brief. Use when the user explicitly asks for an implementation plan, a design proposal, or a plan before substantial work. Does not implement unless explicitly asked.
---

# Implementation plan

Deliberate, evidence-based planning run **before** substantial implementation.
Use the [shared review framing](../../references/review-framing.md) before drafting
steps. Inspect the repository to answer its fit questions. If the result is `RETHINK`,
return the fit paragraph, not a plan. Do not start implementing unless the user asks.

## Two outputs

Pick by what the user asked for. If it is unclear, write the brief and offer the conversion.

- **Decision brief**, for a design proposal or a decision: the output structure below, with
  grouped steps. Label it **Decision brief — not execution-ready**.
- **Executable plan**, when someone will execute it: convert the brief once into one canonical
  plan in the `writing-plans` task format (from the superpowers skills): `### Task N:` headings;
  exact Files; Interfaces with Consumes/Produces; concrete checkbox steps and commands with
  Expected results. Keep the brief's evidence and decisions as the plan preface. Do not hand
  grouped prose steps to a `Task N` executor or rewrite the same decisions into a second
  competing plan. Run second-opinion before implementation as required.

Find applicable project guidance and review profiles with the shared contract's
[Profile provenance](../pr-closeout/references/project-review-contract.md#profile-provenance).
For lane-coordinated work, also name repo/worktree ownership, dependencies and plan task IDs
so the coordinator can pass them into lane prompts. Handoffs retain pending decisions and
unchecked coverage.

## Steps

1. **Inspect** the relevant source, tests, docs, config, interfaces, data
   models, dependencies, and analogous implementations. Reuse the design's
   [ground-truth ledger](../blindspot-pass/SKILL.md#ground-truth-ledger). If no ledger exists, create one from the inspected assumptions before planning. If an existing ledger is stale, rerun its cited checks.
2. **Draft the plan** using the structure below. Give the reviewer the context and
   open question from the shared framing. After review, include the
   [second-opinion synthesis](../second-opinion-core/SKILL.md#post-review-synthesis)
   rather than creating another home for the “Simpler design?” checkpoint.

## Output structure

- **Outcome and fit** — the observable end state and the answers to the shared framing questions.
- **Evidence and constraints** — what the repository shows, each tied to a
  file/test/doc. Flag conflicts between sources rather than silently resolving.
- **Decisions for review** — ordered by review risk:
  1. observable behavior and UX,
  2. architecture and boundaries,
  3. data models and interfaces,
  4. compatibility and migration,
  5. security and failure handling,
  6. deployment and operations,
  7. testing and verification.
- **Alternatives and tradeoffs** — for each significant decision, the option
  chosen and what was rejected and why.
- **Ordered implementation steps** — the sequence of changes; keep mechanical
  edits concise and grouped. In an executable plan these become the `Task N` blocks.
- **Testing and verification strategy** — what will be run to prove correctness.
- **Adaptation points** — assumptions that may change during implementation and
  what would trigger revisiting the plan.
- **Explicit exclusions** — what is deliberately out of scope.

Keep it concise. Do not pad mechanical work; spend the detail on the decisions a
reviewer would challenge.
