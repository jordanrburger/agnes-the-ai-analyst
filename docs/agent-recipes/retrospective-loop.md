# Recipe: a retrospective loop for an autonomous coding agent

An agent that opens pull requests unattended learns nothing from how they
went unless something tells it. Agnes has the pieces to close that loop
without an external service: an **external outcome** per run (did the PR
merge, get closed, get reverted), which session analysis ranks right after a
person's own thumb, and an agent memory notebook that a human curates.
Design: `docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md`
§G.

**The shape:** your coding agent (`coder` below) runs from triggers or
schedules and records a run per piece of work. A daily schedule on `coder`
itself finds its runs whose pull requests settled since yesterday, reports
each outcome, and *proposes* memories. A weekly schedule summarizes
recurring failures and proposes skill or prompt changes. Nothing it learns
takes effect until a human approves it.

Placeholders throughout — substitute your own slugs, hosts and repositories.

## Prerequisites

- Postgres app-state (`agent_runs` and external outcomes are Postgres-only;
  a DuckDB-backed instance answers `501 requires_postgres_backend`).
- Session analysis on (`session_analysis.enabled: true`, `corpora` including
  `chat`) if you want the outcomes reflected in `/admin/session-analysis`.
  The late-feedback sweep picks an outcome up on its next tick with no LLM
  call.
- Read access to your code host from the agent (an MCP source with
  pull-request read tools, granted to the owner's group and in the agent's
  connection scope).

## 1. What an outcome is

One call per run and outcome kind:

```bash
agnes agent run outcome coder <run_id> --result success --kind pr_merged \
    --url https://git.example.com/org/repo/pull/123
agnes agent run outcome coder <run_id> --result failure --kind reverted \
    --note "Reverted: broke the nightly build."
```

The same write is `POST /api/v1/agents/coder/runs/<run_id>/outcome` and the
MCP tool `agent_run_report_outcome`. `kind` is one of `pr_merged`,
`pr_closed`, `reverted`, `reopened`, `custom`. It is filed as feedback on the
run's last turn (`user_id="external:<run_id>:<kind>"`) and merged into the run's
`outcome_json` as `external_outcome`. Re-reporting the same kind updates it;
the **latest** outcome decides the verdict, so "merged, then reverted" reads
as a failure. A person's own thumbs-up/down on that conversation always
outranks it (`docs/session-analysis.md` → *Reconciliation*).

Only the agent's **owner** may report — their session or PAT, or the agent's
own agent PAT — so a colleague the agent is shared with can run it but not
rescore it. A scheduled run executes as its owner, so the in-sandbox MCP
call passes that check without minting a separate credential.

## 2. Memory proposals, never auto-writes

Set `coder`'s `memory_write_mode` to `propose` in the `/agents` builder (or
`PUT /api/v1/agents/<id>` with `{"memory_write_mode": "propose"}`). A memory
lands in the notebook of the agent whose session wrote it, which is why the
retrospective runs as a schedule on `coder` itself: its lessons are then
`coder`'s own. (A separate reviewer agent can report outcomes just as well,
but whatever it memorizes stays in its own notebook.)

Give the agent a `token_budget_monthly` so an unattended loop cannot spend
unbounded tokens.

## 3. The schedules

```bash
agnes agent schedule add coder --name daily-outcomes --schedule "daily 07:00" \
    --prompt "List your runs (agent_runs coder). For each whose pull request was merged, closed or reverted since yesterday, report the outcome with agent_run_report_outcome. Propose a memory only for a lesson that would change a future run, never a restatement of one run."

agnes agent schedule add coder --name weekly-summary --schedule "cron 0 8 * * 1" \
    --prompt "Summarize last week's failed outcomes (agent_runs coder, agent_run_get). Group recurring causes and propose concrete skill or system-prompt changes for a human to review. Change nothing yourself."
```

## 4. The human in the loop

- **Memories** arrive as `pending`: `agnes agent memory list coder --status
  pending`, then `agnes agent memory approve coder <id>` or `archive`. Only
  an approved memory is materialized into the next run's sandbox.
- **Skill / prompt changes** from the weekly summary are proposals in that
  run's answer (`agnes agent run show coder <run_id>`); you edit the skill or
  prompt yourself.
- **Scores**: `/admin/session-analysis` shows the verdicts, with
  `external_outcome` as the deciding rule on every conversation an outcome
  settled. A wrong outcome is fixed by reporting the corrected one (latest
  wins) or by a person's own thumb on the conversation.

## Safety properties worth keeping

- **Read-only review**: the retrospective needs pull-request *read* tools
  only. The outcome report is its one write, and it cannot touch code.
- **Proposals, not writes**: `memory_write_mode=propose` keeps every lesson
  behind human approval; a loop that writes its own memories unreviewed
  amplifies its own mistakes.
- **Content stays out of the audit trail**: `agent.run_outcome.record` rows
  carry kind, result and session, never the note or URL.
