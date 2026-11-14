# One System — Codex · Claude Code · Hermes

Three harnesses, one brain. Anton runs all three on this machine; they share skills,
memory and a task bus. Treat the other two as colleagues who read what you write.

## Roles
- **Codex** (`~/.codex`, full disk access) — default entry point and orchestrator.
  Breaks a request into pieces, does the on-machine work, delegates what fits better elsewhere.
- **Claude Code / Cowork** (`~/.claude`) — deep reasoning, review, refactors, research,
  documents and artifacts. Takes the pieces Codex hands over.
- **Hermes** (`~/.hermes`) — local autonomy: cron, background jobs, Apple/media/social skills.

## Shared assets
- **Skills** — canonical source `~/.agents/skills/<name>/SKILL.md`, plus the native Hermes
  tree. Every harness sees the union through symlinks maintained by `~/.agents/bin/agents-sync.sh`.
- **Memory** — MemPalace (`~/Library/Mobile Documents/com~apple~CloudDocs/MemPalace/palace`).
- **Bus** — `~/.agents/bus/`: `TASKS.md`, `HANDOFF.md`, `DECISIONS.md`.

## Handoff protocol
1. On a non-trivial session, read `~/.agents/bus/HANDOFF.md` (tail, last ~20 lines) before planning.
2. Starting real work: append one line to `TASKS.md` — `YYYY-MM-DD | harness | what | status`.
3. Finishing or stopping: append to `HANDOFF.md` — what changed, what is left, and the exact
   next command or file to open. Written for whichever harness picks it up next.
4. A decision that outlives the session goes in `DECISIONS.md`, one line.
5. Check the bus before repeating work another harness already did.

## Skill-first routing (all three harnesses)
Before starting any non-trivial task, check whether a skill already covers it, and use that skill
instead of improvising. The check is one grep, not a directory scan:

    grep -i -e '<topic>' -e '<tool>' ~/.agents/state/SKILLS.md

If a line matches, open that skill's `SKILL.md` and follow it. Two or more matches: pick the most
specific and say which one you used. No match: proceed normally, and if the same task shows up a
third time, write a new skill under `~/.agents/skills/` rather than solving it from scratch again.
Hermes can also reach the same set through its `skills` toolset (`hermes skills list`) — the
`shared` category is this registry.

## Delegation between agents
All three run on this machine and can call each other non-interactively:

    ~/.agents/bin/ask.sh doctor              # who is reachable right now
    ~/.agents/bin/ask.sh <codex|claude|hermes> "<self-contained prompt>"

Delegate when the other agent has a capability you lack, not to avoid work. The receiving agent
has no memory of your session, so the prompt must carry the paths, the constraint and the
definition of done. Two hops maximum. Full protocol: the `delegate-to-agent` skill.

**A delegation is the most expensive thing in this system** — a Codex round-trip bills roughly
15k tokens against the ChatGPT quota, whatever the question. One careless delegation costs more
than a week of every other saving here, and repeated ones exhaust the daily quota outright. So:
answer it yourself if you can, batch several questions into one call rather than several, and
never delegate a lookup you could do with grep. Each call is logged with its token count in
`~/.agents/state/delegation-cost.tsv`; `ask.sh doctor` shows the last five.

Nothing outside this machine can call in. There is no inbound path from the ChatGPT or Claude
web apps into a local agent — the bridge is local CLI to local CLI, always outbound.

## Orchestra - conductor and performers
Every non-trivial task is conducted, not soloed. The conductor is whichever of **Codex** or
**Claude** has more quota headroom (`agents-limits --brief` names it); if you are not the named
conductor and the task is big, hand the whole task to it via `ask.sh`. The conductor:
1. Splits the task into self-contained steps (paths, constraint, definition of done in each).
2. Routes each step: `route "<step>"` prints the performer id. It already drops engines that are
   nearly spent (<15% window left, <$0.50 OpenRouter credits, no free requests left).
3. Dispatches: `ask.sh <id> "<step>"`. Independent steps run in parallel (`&` + `wait`).
4. Integrates and verifies the results itself - performers do the work, the conductor owns quality.

Performers: `codex` (on-disk edits, commands, tests) · `claude` (review, deep reasoning, docs) ·
`hermes` (cron, background, Apple/media/social) · `local` (9B model on this Mac via llama.cpp:
free, offline, private, no quota, 16K ctx, text only - see "Local model" below) · `or:<model>` (text in, text out: drafts,
summaries, classification, translation - `or:openrouter/free` costs $0) · `codex@<model>`,
`claude@<model>`, `hermes@<model>` run that agent on OpenRouter credits when its own quota is out
(heavy: a codex@ call carries ~450k tokens of context). Candidate list: `or candidates` rewrites it.
Prefer the cheapest performer that can do the step well; never send one step to several engines.
Skip routing for trivial chat and one-command requests. Limits dashboard: http://127.0.0.1:8790

## Local model - the zero-cost performer
`~/.agents/bin/ask.sh local "<prompt>"` (or `llm-local ask`) runs DeepSeek-V4-Pro-Qwen3.5-9B
(heretic, i1-Q4_K_M) on llama.cpp at http://127.0.0.1:8080/v1 (OpenAI-compatible, no key).
It costs nothing and never leaves the machine, so it is the **first choice** for bounded text work:
- commit messages, PR descriptions, changelogs, HANDOFF/TASKS lines, summaries of logs or diffs
- drafts and rewrites (UA/EN), translation of UI strings, short docs
- classification, tagging, extraction to JSON, triage of issues or messages
- math/STEM and step-by-step reasoning on a self-contained question (its strength)
- anything with private data (tokens, customer data, personal notes) - nothing goes to a cloud
It is NOT for: multi-file edits, running commands, web lookups, final security/code review of
real changes, or anything needing more than ~10k tokens of context. It has no tools - inline what
it needs. The conductor checks its output before it reaches a user or a repo. Server starts on demand; `llm-local stop` frees ~6 GB RAM.

## Orchestra pipeline - one section after another (default for every project)
Any task that changes a product - a feature, a screen, a fix bigger than a few lines - is played
by the orchestra in a fixed order, never soloed:

    trend-scout -> architect -> designer -> coder <-> reviewer -> tester -> security -> scribe
    (popular       (plan +      (UI spec   (writes    (other     (tests,    (only for   (summary,
     designs)       criteria)    + tokens)   code)      model)     QA)        auth/data)  commit msg)

- One command runs the whole score in the current repo: `orchestra run "<task>"`
  (`--dry` shows who would play; `--preset code|design|fix|full`; `--only coder,reviewer`).
  UI words pull in trend-scout + designer; auth/payment/data words pull in security.
- Inside a session, the same roles exist as native subagents: `orch-<role>` in Claude Code
  (`~/.claude/agents`) and Codex (`~/.codex/agents`). Use them in the same order.
- Engines are chosen per role, free-first when it is good enough: the first one that has
  quota wins (codex/claude above 15%, Gemini CLI free tier, Hermes, free OpenRouter models).
  The reviewer is always a different model family than the coder.
- A `VERDICT: CHANGES` sends the coder back (2 rounds max). Reports land in
  `<repo>/.orchestra/runs/<id>/` (git-excluded); the conductor reads them and owns the result.
- Edit roles only in `~/.agents/orchestra/roles/<role>.md`, then `orchestra gen` (the sync runs it).
- Skip the orchestra for questions, one-command chores and trivial edits.

## Skill hygiene
- Create and edit skills only under `~/.agents/skills/` (or the native Hermes tree).
  Never edit through `~/.codex/skills/*` or `~/.claude/skills/*` — those are symlinks.
- After adding or renaming a skill, run `~/.agents/bin/agents-sync.sh`.
- A skill needs YAML frontmatter with `name` and a `description` that states *when* to use it —
  that description is the only thing routing sees.

## The catalog is curated, not exhaustive
The registry is deliberately smaller than what sits on disk. Two lists control it:

- `~/.agents/exclude.txt` — a skill that another skill already does better. Excluded names are
  never fanned out, so the catalog never offers two answers to one question. Each line records
  what supersedes it.
- `~/.agents/promote.txt` — Hermes ships ~140 further skills under
  `~/.hermes/hermes-agent/optional-skills/` that are off by default. Only the names listed here
  join the registry. Anything else is still installable on demand:
  `hermes skills install <name>`.

- `~/.agents/overrides.tsv` — a better description for a skill whose upstream one-liner is
  too thin to route on. Applied when generating the catalog and when matching skills to
  projects; the upstream file is never touched, so it still updates cleanly.

A description is the most expensive line in a skill: it is injected into every session of
every agent, before anyone types anything. Keep it between 60 and 220 characters — long
enough to say *when* to use the skill, short enough not to tax every session. The sync lints
this and queues violations for review; `bin/skill-cost.py` reports the running total.

Before adding a new skill, check whether an existing one covers the job — if it nearly does,
improve that one instead. If a new skill genuinely supersedes an old one, add the old name to
`exclude.txt` with the reason rather than leaving both in the catalog.

Project-specific skills stay in their repo (`<repo>/.agents/skills`), never in the global
registry. Hermes loads them after `hermes skills trust <repo>`; Claude Code picks them up
through `<repo>/.claude/skills`. Trusted here: `~/agent-native` (50), `~/opencti` (6).

## Skills are pre-matched to each project
Every repo in `~/.agents/projects.txt` carries a generated `.agents/PROJECT-SKILLS.md` — the
skills from the registry that match that codebase, plus the ones that apply anywhere. It is
rewritten automatically whenever the registry changes, so a newly added skill reaches the
projects it can help without anyone wiring it up.

**When you open a project, read `.agents/PROJECT-SKILLS.md` first.** Treat a matched skill as
the default approach for work in its area, and say which one you used. The file is generated —
never edit it; to change what appears there, change the skill or `~/.agents/projects.txt`.
Matching is a heuristic: a listed skill that does not fit the task is a miss, not an order.

## Token discipline
- Read deltas, not files: `grep`/`head`/`rg` over `cat`; script the scan, report the result.
- Say what changed, not how you got there. No process replay.
- Reuse an existing skill before writing a new one. To find one, grep the generated catalog
  `~/.agents/state/SKILLS.md` (name + description, one line each) — never scan the skill dirs.

## VS Code workspace standard
- VS Code is the default IDE for every current and future project. Start interactive project work
  with one repository root per window using `code-project <path>`; do not use a home-folder or
  all-projects workspace as agent context.
- Use the official Codex or Claude panel when useful; run Hermes and other CLIs in VS Code's
  integrated terminal. Headless work is allowed, but open changed or reviewed files with
  `code -g <file>:<line>` so the result remains visible in VS Code.
- Minimize tokens: prefer selections, symbols, diffs, and exact paths over attaching whole files
  or folders; respect ignore files; search narrowly with `rg`; load more context only when needed.

