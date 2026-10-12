# Agents that work for you

**In Agnes:** Agents

Set up a focused assistant once, then let it help on demand, run on a schedule, or start when something happens in another system.

> **Status:** Available

**Requires:** web chat turned on for your groups (an agent answers as a chat) and an AI provider key on the server

Not sure whether you need a chat, an agent, an artifact or a data app? See [Which should I use?](p00-front#which).

## Why it matters {#why}

Much of a team's AI work is the same job again: the same instructions, the
same tables, the same Monday summary. A chat starts from zero each time and
cannot run while nobody is at the keyboard.

An agent is a narrower, named version of your chat: one role, only the data
and tools you attach. It helps whoever asks, runs on a schedule, or starts when
another system sends it work.

**Scenario.** An analyst builds a "Pipeline digest" agent over the sales data
package, schedules it for every weekday at 07:00 UTC and shares it with the
sales group. The digest is ready before the morning meeting, and anyone in
the group can ask the agent a follow-up in chat. Where the sales data has
row-level rules, each person sees only their own rows.

## What you can do {#can-do}

### Set it up once

**Build it in conversation** · Available — Describe the job; the builder
drafts the role, instructions and what to attach. Every field stays editable,
or start from a template.

**Decide what it can reach** · Available — Attach data packages, files,
skills and connections to systems such as a ticket tracker. Outside that, the
agent says it cannot help.

**Try it, then mark it ready** · Available — **Preview** is a real
conversation with the current setup. **Mark ready** puts the agent in the
chat picker and fixes the short name scripts use to reach it.

**Keep usage in check** · Available — A monthly usage limit stops the agent
for the rest of the month once it has used its allowance of AI processing,
instead of running up cost. You can also pin it to one AI model.

**Let it keep notes** · Available — New notes it learns wait for your
approval by default.

### Help on demand

**Chat with it and share it** · Available — Pick the agent in chat, or share
it with your groups. Colleagues can use it but not change it, and it tells
them up front which of its tools they cannot use.

**Answer in a Slack channel** · Admin turns on — Mentions of the Agnes bot
in a bound channel go to the agent. Needs the Agnes app installed in Slack and
the channel allowed by an admin.

**Talk to it by voice** · Experimental — Call an agent in the browser or by
phone. See [Chat with Agnes](p01-ask-agnes).

**Hand off a sub-task** · Available — An agent can pass one request to
another agent you may run, which works as you.

### Work on a schedule

**Schedules** · Available — Every few hours, daily at set times, or on chosen
weekdays (all times UTC), up to 20 per agent. **Run now** tests one. A run
that failed or needed an answer while nobody was watching appears on the
**Schedules** tab with a suggested next step.

### Work when something happens

**Start from another system** · Admin turns on — GitHub, Linear or any script
sends the agent work through a signed web address: a ticket arrives, the agent
picks it up. **Requires:** set up by your operator.

**Answer another program** · Available — A script asks the agent with an
agent token and gets the answer as text or as data in a format you define.
Long jobs return a reference to collect later.

### Keep track of runs

**Run history** · Available — Every run with its status, cost, why it ended
and what the agent did.

**Stop a run** · Admin turns on — Cancel a waiting or running run; the answer
says whether the stop is confirmed and what the run had already bought.

## How it looks {#looks}

```screenshot
path: /agents
state: list with 4+ agents — one owned and ready, one draft, one shared by a colleague (owner shown), one with a schedule; card footers show "Only you", "Shared · 2" and "Waiting · 1"
crop: agent cards only, without the rail
caption: Your agents and the ones shared with you, each with its owner and sharing status.
```

```screenshot
path: /agents (builder open on one agent)
state: builder conversation on the left with a drafted configuration; configuration panel on the right showing Identity, Data & resources with one data package, Capabilities with one connection
crop: builder area, both panes
caption: The builder pairs a conversation with an editable configuration.
```

```screenshot
path: /agents (builder, Preview open)
state: Preview conversation answering a question, status line "Thinking… · ran agnes_catalog, agnes_schema"
crop: Preview pane
caption: Preview is a real conversation with the agent as it is configured now.
```

```screenshot
path: /agents/schedules
state: three schedules across two agents, one weekday schedule at 07:00 UTC, one "needs you" card showing a failed run and a "Try again" action
crop: schedules list and the attention card
caption: Every schedule in one place, with the runs that need a person.
```

**Walkthrough.** On **Agents**, create an agent, tell the builder its job,
attach only what it needs, test it in **Preview**, **Mark ready**, then add a
schedule or **Share** it.

## Who controls it {#controls}

- **What an agent can reach.** Its owner's access, narrowed by what the owner
  attached; if the owner loses access, so does the agent. One exception: an
  admin may grant an item to an agent directly.
- **Shared agents.** Colleagues use the agent's reach, which comes from its
  owner, not their own, so check what you attached before sharing. Row-level
  rules still apply to the person asking: each sees only their own rows.
- **The owner** configures everything; others see a run's content only if
  they started it.
- **Admins** approve each new group an owner shares with (unless the instance
  has no approval step), can delete any agent and revoke its tokens, register
  connections, decide whether tools may change data, set each person's daily
  AI spend limit and cap unattended runs.
- **Turning things on.** Agents are on by default. An admin switches on run
  cancelling and voice calls; starting agents from other systems is set up by
  your operator.
- **Sensitive actions** such as creating or deleting an agent, adding a
  schedule or issuing a token need an interactive sign-in.

---

*Below: for builders*

## How it works {#how}

```diagram
title: What an agent may reach
kind: layers
nodes: Owner's access (groups and grants); Agent scope (what the owner attached); Admin grant to the agent (optional); Effective authority; Caller identity (row-level policies)
edges: Owner's access -> Effective authority: upper bound; Agent scope -> Effective authority: narrows; Admin grant to the agent (optional) -> Effective authority: may add an item the owner lacks; Effective authority -> Caller identity: rows filtered for whoever is asking
caption: An agent's reach is its owner's access narrowed by its scope, plus any item an admin granted to it; row-level policies bind to the caller.
```

```diagram
title: Ways an agent run starts
kind: flow
nodes: Web chat; Slack channel; Schedule; Inbound trigger; Agent API; CLI; Delegation; Agent run; Sandbox; Broker; LLM provider; Data
edges: Web chat -> Agent run; Slack channel -> Agent run; Schedule -> Agent run; Inbound trigger -> Agent run; Agent API -> Agent run; CLI -> Agent run; Delegation -> Agent run: one hop, as the caller; Agent run -> Sandbox: turn; Sandbox -> Broker: every tool and model call; Broker -> LLM provider: model pin and monthly budget checked; Broker -> Data: effective authority enforced
caption: Every surface ends in the same kind of run; the sandbox holds no credentials and the broker checks every call.
```

**Authority is enforced live.** Each agent request runs under a restricted
identity, an `AgentPrincipal`, whose authority is the owner's current grants
intersected with the agent's scope, plus any item a third-party admin granted
to the agent directly. It is recomputed on every brokered call, so revoking a
grant takes effect on the next tool call. An agent never inherits its owner's
admin rights. When someone else drives a shared agent, the principal also
carries that caller's identity, and table access policies bind to the caller.

**The sandbox holds no credentials.** Every model call and every Agnes or MCP
call leaves through the broker, which adds the real key server-side and checks
the agent's pinned model (`model_not_allowed`) and monthly token budget
(`token_budget_monthly`, `429 budget_exhausted`) first. The person's daily
AI spend limit is a separate cap that resets at midnight UTC.

**Every run is recorded.** Chat, schedule, trigger, API or CLI, a run gets one
record with status, usage, `end_reason` (`completed`, `max_turns`,
`context_exhausted`, `budget_exhausted`, `unknown`, ...) and a link to its
conversation. Transcripts include tool calls and any wallet purchases. On a
shared agent, a colleague sees the content of their own runs only: other
people's runs appear with `content_withheld: true`, and their transcripts
answer `403 run_transcript_forbidden`. Transcripts and end reasons need the
Postgres app-state backend.

**Queued runs have a start deadline.** Background, scheduled and triggered
runs wait in a queue. One still waiting 15 minutes after it was accepted is
not started and fails with `start_deadline_passed` (an admin can change the
deadline in Server configuration).

**Durable runs.** With `agent_job_durable_runs` on, runs from the agent API,
schedules, triggers and artifact watches become durable `agent_run` jobs that
the gateway hosting the session completes when the turn ends, instead of a
worker slot waiting for the answer. Postgres with chat on; turn it on only
once every gateway and worker runs a release that consumes those jobs.

**Delegation is depth-1 and runs as the caller.** When agent A delegates,
agent B starts as a fresh child conversation under the original caller's
identity. A child cannot delegate again, and a turn delegates at most once.

**Triggers are signed and rate-limited.** Each trigger has its own URL, a
signing secret shown once, a prompt template, event and payload filters and an
hourly rate limit. Payload values are wrapped in an
`<untrusted_external_content>` marker so the agent treats them as data, not
instructions. The sender gets only `202` and a run id, never the answer. The
run executes as the agent's owner.

**Setup notes.**

| Capability | Switch | Who turns it on | Needs |
|---|---|---|---|
| Agents | `agent_profiles` (on) | Operator only (`editable=False`, restart) | — |
| Inbound triggers | `agent_inbound_triggers` (off) | Operator only (`editable=False`; `instance.yaml` `agents.inbound_triggers.enabled`) | Postgres |
| Durable runs | `agent_job_durable_runs` (off) | Admin, Server configuration | Postgres, chat on |
| Stop a run | `agent_run_cancel` (off) | Admin, Server configuration | Postgres |
| Voice calls | `voice_calls` (off) | Admin, Server configuration | Postgres, voice secrets |

## Build on it {#build}

### Complete example: a weekday digest your script can also ask

**Prerequisites.** Web chat is on for your groups. You own an agent with the
address `pipeline-digest`, its scope fully selected (the default for a new
agent) with the sales data package attached, and it is marked ready. The
setup commands below need an interactive sign-in; with a personal access
token the server answers `403`, so do those steps on **Agents** if that
happens.

```bash
agnes agent scope set pipeline-digest --data-package <sales-package-id>
agnes agent schedule add pipeline-digest --name weekday-digest \
  --schedule "cron 0 7 * * 1-5" --prompt "Summarise yesterday's pipeline changes"
agnes agent token pipeline-digest --name digest-script
```

The schedule fires every Monday to Friday at 07:00 UTC; its first run is the
next matching time. The token is printed once and can act only as this
agent. Your script then asks the same agent a question:

```bash
curl -sS -X POST https://<your-agnes>/api/v1/agents/pipeline-digest/responses \
  -H "Authorization: Bearer $AGENT_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{"input": "Which five deals moved stage yesterday?", "timeout_s": 120}'
```

**Expected result.** `200` with `answer`, `session_id`, `response_id` and
`usage`. If the agent is still working at `timeout_s`, the answer is `202`
with a `job_id` (and usually a `run_id`): do not resend, fetch it with
`GET /api/v1/jobs/{job_id}` and the same token. Send
`"response_format": {"type": "json_schema", "schema": {...}}` to get a
validated `parsed` object.

**Typical errors.** `403 agent_pat_wrong_agent` (the token belongs to another
agent), `403 chat_access_denied` (the account cannot use chat),
`403 agent_not_selected_mode` when issuing a token for an agent whose scope is
not fully selected, `429 concurrency_cap` with `open`, `cap` and the sessions
holding the slots. Retrying with the same `Idempotency-Key` never starts a
second run.

### Reference

Request body: `input` (required), `background`, `timeout_s`, `metadata`,
`response_format`, `mandate` (a one-run spending budget, see
[Agents that can pay](p11-agent-wallet)).

| Need | Route |
|---|---|
| Manage agents, scope, tokens, memory | `/api/v1/agents`, `PUT /api/v1/agents/{agent_id}/scope`, `POST /api/v1/agents/{agent_id}/tokens`, `/api/v1/agents/{agent_id}/memories` |
| Schedules | `/api/v1/agents/{slug}/schedules` |
| Triggers (owner) and firing one (sender) | `/api/v1/agents/{slug}/triggers`, `POST /api/v1/triggers/{trigger_id}/fire` |
| Outbound webhooks on job completion | `/api/v1/agents/{slug}/webhooks` |
| Runs and transcripts | `GET /api/v1/agents/{slug}/runs`, `.../runs/{run_id}/transcript` |
| Cancel a run | `POST /api/v1/agent-runs/{run_id}/cancel` |
| Admin: delete an agent, revoke its tokens | `DELETE /api/admin/agents/{agent_id}`, `POST /api/admin/agents/{agent_id}/revoke-tokens` |

CLI:

```bash
agnes agent list
agnes agent create "Pipeline digest" --description "Weekday pipeline summary" --status draft
agnes chat pipeline-digest
agnes agent ask pipeline-digest "What changed since Friday?" --background
agnes agent job <job-id> --wait
agnes agent runs pipeline-digest
agnes agent run show pipeline-digest <run-id> --transcript
agnes agent run cancel <run-id>
agnes agent memory list pipeline-digest
agnes agent scope set pipeline-digest --slack-channel <channel-id>
agnes agent trigger create pipeline-digest --name tickets --verifier agnes --prompt-file ./prompt.j2 --event ticket.created
```

MCP (from Claude, Cursor or another client connected to Agnes): `agent_ask`,
then `agent_job_get` for long runs, `agent_runs`, `agent_run_transcript`,
`agent_run_cancel`, and `agent_session_files` to fetch files a run produced.

## Extend it {#extend}

- **Connections (MCP sources)** — attach any MCP server your admin registered
  under **Capabilities**; tools that change data need an admin's write grant.
- **Agent credentials** — give an agent its own token for an MCP source or a
  github.com token limited to listed repositories, so unattended runs act
  under the agent's identity (`agnes agent credential set`).
- **Inbound triggers** — verifiers for `agnes` (generic HMAC), `github` and
  `linear`; any system that can sign a webhook can start a run.
- **Outbound webhooks** — `job.completed` / `job.failed` events signed with
  `x-agnes-signature`, to chain an agent into other workflows.
- **Recipes** — worked examples in the repository: an autonomous
  ticket-to-pull-request coding agent, an announcement-drafting agent bound to
  a Slack channel, and a retrospective loop that lets a coding agent learn
  from how its pull requests ended.

## What's next {#next}

Designed, **not available yet**:

- A home page per agent (`/agents/<slug>`) with its runs, pinned agents in the
  side rail and an embedded chat.
- Keeping a question an unattended run asked, so a person can answer it and
  the run resumes, with push notifications.
- A page for reviewing an agent's notebook; today notes are reviewed from the
  CLI or the API.

## Learn more {#more}

- User guide: `/documentation/agents`; voice: `/documentation/voice-calls`
- [Chat with Agnes](p01-ask-agnes) — chat, Slack and voice
- [Company data and access](p02-trusted-data) — what an agent can attach
- [Skills and plugins](p08-skills-and-plugins) — capabilities
- [Connect your own tools](p09-your-tools) — CLI and MCP
- [Governance, privacy and cost](p10-governance)
- [Agents that can pay](p11-agent-wallet)
- [Technical deep dive](t-technical-deep-dive) — agent runtime

<!-- sources: app/user_docs/agents.md, docs/agents.md, docs/agent-credentials.md, docs/agent-recipes/announcement-drafting-agent.md, docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md, docs/superpowers/specs/2026-09-09-agent-operations-surface-design.md, app/switches.py (agent_profiles, agent_inbound_triggers, agent_job_durable_runs, agent_run_cancel, voice_calls), app/auth/session_principal.py (AgentPrincipal, admin grant exception, caller-bound policies), app/api/admin_agents.py (DELETE /{agent_id}, POST /{agent_id}/revoke-tokens), app/api/agent_runtime.py, app/api/agents_admin.py (create_agent_token, agent_not_selected_mode), app/api/agent_schedules.py, app/api/agent_triggers.py, app/api/agent_webhooks.py, app/api/broker_agent_policy.py, app/auth/dependencies.py (require_session_token), src/scheduler.py, services/slack_bot/events.py, cli/commands/agent.py, cli/commands/agent_trigger.py, app/api/mcp/foundation_tools.py, changelog.d/teag-292-owner-agent-sharing.md, changelog.d/3585-shared-agent-tool-preflight.md, changelog.d/3613-agent-run-end-reason.md, changelog.d/3616-agent-run-limits.md, changelog.d/agent-run-transcript.md, changelog.d/3583-agent-run-cancel-surfaces.md, changelog.d/agent-switchboard.md, docs/product/product-pages/REVISION-1.md, docs/product/product-pages/research/astra-review-1.md -->
