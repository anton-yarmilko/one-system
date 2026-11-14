# one-system

**Codex, Claude Code and Hermes working as one team on a single Mac** — a shared skill registry,
a task bus, cross-agent delegation, cost-aware routing and an ordered "orchestra" pipeline for
product work.

This is the toolkit I use every day to build my own projects (for example the
[BÜRO app](https://github.com/anton-yarmilko/buro-app) and
[bureau-api](https://github.com/anton-yarmilko/bureau-api)). It is published as a reference
implementation of a personal setup, not as a packaged product.

## The problem it solves

Running several AI coding agents side by side quickly gets messy: each has its own skills folder,
none knows what the others did, and it is easy to burn a day's quota on one careless call.
one-system makes them behave like colleagues:

| Piece | What it does |
| --- | --- |
| Shared skills | One canonical `~/.agents/skills` tree, symlinked into every agent |
| Curated catalog | `exclude.txt` / `promote.txt` keep one best skill per job |
| Project matching | Each repo gets a generated list of skills that fit its codebase |
| Task bus | `TASKS.md`, `HANDOFF.md`, `DECISIONS.md` shared by all agents |
| Delegation | `ask.sh <agent> "<prompt>"` calls another agent non-interactively |
| Routing | `route` picks the cheapest engine that still has quota for a step |
| Orchestra | `orchestra run "<task>"`: scout → architect → designer → coder ↔ reviewer → tester → security → scribe |
| Cost tracking | Token / USD log per call, a limits dashboard, a lint on skill-description size |

## How it fits together

```mermaid
flowchart LR
    U[Task] --> C{Conductor<br/>Codex or Claude}
    C -->|route| R[route]
    R --> CX[Codex<br/>on-disk edits]
    R --> CL[Claude Code<br/>review, reasoning]
    R --> HM[Hermes<br/>cron, background]
    R --> LO[Local 9B model<br/>free, private]
    R --> OR[OpenRouter<br/>free / paid models]
    CX & CL & HM --> BUS[(Task bus<br/>TASKS / HANDOFF / DECISIONS)]
    SK[(Shared skills<br/>~/.agents/skills)] -.symlinks.-> CX & CL & HM
```

## Repository layout

```text
bin/
  agents-sync.sh       sync engine: symlinks, catalog, description lint, project matching
  agents-bootstrap.sh  one-time setup + launchd job for periodic sync
  ask.sh               agent-to-agent delegation (codex | claude | hermes | local | or:<model>)
  route                picks a performer for a step from live quota/credit state
  orchestra            runs the ordered role pipeline in the current repo
  agents-limits.mjs    local dashboard of remaining quota and recent calls
  or, llm-local        OpenRouter and local llama.cpp clients with cost logging
  project-match.py     matches registry skills to each repo (TF-IDF style weighting)
  skill-cost.py        how many tokens the skill catalog costs every session
  skill-inventory.py, skill-overlap.py   catalog audits
orchestra/roles/       role prompts for the pipeline (architect, coder, reviewer, ...)
config/                exclude / promote lists for the curated catalog
docs/AGENTS.md         the shared contract injected into every agent's instructions
```

## Design choices worth noting

- **Delegation is treated as the most expensive operation.** A Codex round-trip costs ~15k tokens
  whatever the question, so the contract tells agents to batch, answer locally, and never delegate
  a lookup that `grep` can do. Every call is logged.
- **Skill descriptions are budgeted.** They are injected into every session of every agent, so the
  sync lints them to 60–220 characters and reports the total.
- **The reviewer is always a different model family than the coder**, and a `VERDICT: CHANGES`
  sends work back (two rounds max).
- **Private data stays local.** Bounded text tasks with personal or customer data go to a local
  model first; nothing leaves the machine.
- **Secrets live in the macOS keychain**, never in files: scripts read keys with
  `security find-generic-password`.

## What is not in this repository

The live state (`state/`), the task bus contents, my personal profile, backups and the third-party
skills themselves are deliberately excluded. Paths assume macOS and `~/.agents` as the install
location.

## License

MIT — see [LICENSE](LICENSE).

Built by [Anton Yarmilko](https://www.linkedin.com/in/anton-yarmilko).
