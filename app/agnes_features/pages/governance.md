# Governance, privacy and cost

**In Agnes:** Admin, Activity center, Notifications

Every person and every agent works only with the access they were given, and you can see where data goes, who approved what, and what it cost.

> **Status:** Available

## Why it matters {#why}

Putting AI in front of company data raises the same questions: who can
see what, where the data goes, whether an agent can act without approval,
and what it costs. In Agnes the same rules apply in the web chat, Slack,
the command line, Claude Code and any connected assistant, and every change
and AI call leaves a record.

**A scenario.** A sales manager asks for last quarter's revenue by
customer. A row policy shows her only her region, says so, and masks
customer emails. Her question, the tables it read
and its cost appear in her **Activity center**.

## What you can do {#can-do}

### Access

**Your access comes from your groups** · Available — Groups are granted
data packages, knowledge, plugins, tools and agents, and you see everything
your groups are granted. There is no "deny" rule. Artifacts can also be
shared with named people. Groups can sync from Google, Okta or Microsoft
(Microsoft: Admin turns on).

**Agents stay within their owner's access** · Available — An agent may be
narrowed further by its scope; an admin may also grant it an item
directly. Colleagues use a shared agent with its access, but row policies
follow the person asking. In a shared chat, everyone is limited to what all
participants can see together.

**Simulate a person** · Available — See what someone gets and through
which group before you tell them.

**Row and column policies** · Admin turns on [access_policies] — One policy per table limits
rows or masks columns for the person asking, who is told the slice is
filtered.

### Where data goes

**Runs where you decide** · Available — Self-hosted, on the managed cloud
or your own servers. It sends no usage data of its own accord: it contacts
your sign-in provider, AI model provider and the data sources and MCP
servers you connect, plus the services of features you turn on: Slack,
Telegram, an email relay, marketplace git repositories, voice calls and the
wallet's payment network. Four optional features let usage numbers leave or
be read, each off until it is turned on for the instance: OTLP trace export
to a collector the operator names (token counts and sizes, and text only
under a recorded policy), usage reporting (content-free event metadata sent
to a receiver an admin enters), maintainer access (the operator reads
operating numbers with a service account of their own), and the ops export
(the same operating numbers, written once a day to a Storage bucket the
operator names, which an admin can switch off for good). The
operator guide lists every destination.

**Maintainer access** · Admin turns on — The operator is whoever runs the
host: your organization on its own servers, or the company that hosts the
instance for you. When an admin turns this on (it applies after a restart),
the seeded **Maintainer** group can read a set of tables of operating numbers
about the instance: LLM spend and errors, sessions, tool and action counts,
extraction runs, issue counts, counts of people, the outcomes of analysed
conversations and the health of the company-memory loop. Most are totals per
day. A few list the most recent calls, failures and sessions, one row each,
with opaque identifiers only (trace, session, correlation and job ids). No
table has an account id, an email address or a column holding a prompt,
message, title, body or query text, and the memory tables cover
organisation-wide memory only, never a person's own. Opaque ids can be matched
against logs the operator holds, so they are not unlinkable. Short labels such
as a tool, origin or model name pass through a filter that accepts any short
identifier-like text, and some are reported by clients. On an instance with
one active person, a day's totals are that person's numbers. The operator
reads them with a service account that an admin adds to the group (an admin
can add a person too), through the same query API as any other table. Maintainer
access sends nothing out (the ops export is the separate feature that does),
and a service account can never be an admin.
Turning the switch off applies at once: nothing can query the tables then,
admins included. An admin can also revoke the account's tokens, remove its
grant or remove tables from the package. Turn it on only if your organization
has agreed to it; changing the setting is recorded in the audit log like any
other.

**Your laptop and your own AI tools** · Available — `agnes pull` copies
the data packages you are granted; a table kept on the server is not
copied, though you may receive your own filtered slice of a policied one.
An assistant you connect passes what you may see to its provider (see
[Connect your own tools](/features/your-tools)).

**Keys stay on the server** · Available — The chat agent holds no real
key; Agnes adds it and checks access on every call. **Requires:** web chat,
which an admin turns on.

**Anonymize documents** · Admin turns on — SharePoint folders marked
"anonymize" are pseudonymized before storage. Emails, IBANs, national ID
numbers and phone numbers are matched by pattern; names and companies are
replaced only when automatic detection finds them, so one can be missed.

### Approvals and records

**Approvals** · Available — Actions that change things ask: **Allow
once**, **Allow for session** or **Deny**; writes to an artifact always
ask. A scheduled agent may change data only with tools its owner approved
in advance.

**Guardrails** · Available — The chat sandbox refuses risky commands;
Store items are checked before others install them.

**Audit log** · Available — Admin actions and changes to anyone's setup,
on one timeline, kept 365 days by default.

**Notifications** · Available — **Needs you** keeps work waiting on you;
**Updates** holds mentions and shares. Copies can go to email, Slack or
Telegram (Telegram: Admin turns on; **Requires:** set up by your operator).
Telegram only notifies; you cannot ask it questions.

**Report a problem** · Admin turns on [issue_reports] — People report a problem from the
Help menu (Agnes attaches the page and recent errors) and follow replies
in **My reports**; admins answer in **Issue reports**.
**Requires:** Postgres app-state.

### Oversight

**Admin mode** · Available — Admins work in a separate admin view
(**Exit admin** leaves it) and can pause admin rights in one browser from
their profile.

**Adoption** · Available — Admins see who uses Agnes, how often, and
which skills are used most.

**Session analysis** · Admin turns on [session_analysis] — Sorts conversations by task,
failure type and sentiment, so admins see where people get stuck. Costs
one AI call per conversation.

### Privacy

**Private sessions** · Available — A Claude Code session marked
`/agnes-private` is never uploaded; marking it removes an uploaded copy.

**Memory mining is your choice** · Available — Your sessions are used only
if you opt in; an admin starts each run and reviews the proposals (see
[Company knowledge](/features/company-knowledge)).

### Cost

**Usage and cost** · Available — The **Activity center** shows your
sessions, tokens and estimated cost. Chat has a daily limit per person,
agents can have a monthly cap, and warehouse queries have cost guards.

## How it looks {#looks}

```screenshot
path: /admin/users
state: simulate mode with one analyst selected, showing groups, granted packages, and the "not shared with them" list
crop: main content, without the rail
caption: Simulate a person answers "why can't she see it?" before anyone asks.
```

```screenshot
path: /chats
state: a conversation paused on an approval card with Allow once / Allow for session / Deny
crop: the approval card and the message above it
caption: Actions that change things wait for a person to allow them.
```

```screenshot
path: /me/activity
state: an analyst with a week of sessions; tokens by day and model, estimated cost
crop: main content
caption: Every person sees their own usage and estimated cost.
```

## Who controls it {#controls}

| Who | Controls |
|---|---|
| Every person | Private sessions, workspace export, memory-mining consent, own notifications, approvals in own chats |
| Agent owner | The agent's scope, model, monthly cap and unattended tools |
| Admin | Groups, grants, sign-in, policies, limits, switches, audit log, everyone's usage; can delete any agent and revoke its tokens |

**What your organization provides:** sign-in (Google, Microsoft, Okta or
another OpenID Connect provider, a Keboola stack, an email link or a
password), data sources, an AI model provider account and an admin.

**Who operates it:** the operator is whoever runs the host. That is your
organization when it runs the instance on its own servers, and the company
that hosts it when it runs on a managed cloud. Admins control what Agnes
does inside the instance; the operator controls the host it runs on.

Admins can read chat and uploaded session transcripts, so keep the Admin
group small.

---

*Below: for builders*

## How it works {#how}

```diagram
title: One request, the same checks everywhere
kind: layers
nodes: Sign-in (Google, Microsoft, Okta or another OpenID Connect provider, a Keboola stack, an email link or a password); Groups (admin-added or synced); Grants on resources; Agent scope (owner access ∩ agent scope); Access policy (rows/columns for the caller); Broker (adds credentials, enforces model and budget); Audit log and usage ledger
edges: Sign-in -> Groups: who you are; Groups -> Grants: what you may use; Grants -> Agent scope: narrowed for agents; Agent scope -> Access policy: per-caller row filter; Access policy -> Broker: outbound calls; Broker -> Audit log and usage ledger: recorded
caption: Web chat, Slack, CLI, MCP and the agent API pass through the same layers; none of them adds access. The access policy filters rows and columns for the caller on server-side reads.
```

```diagram
title: Where Agnes runs and what leaves your network
kind: context
nodes: Agnes (one image: API, gateway, worker); Postgres; People and their AI tools; Identity provider; AI model provider; Data sources and MCP servers you connect; Services of features you turn on (Slack, Telegram, email relay, marketplace git hosts, voice calls, wallet network and merchants)
edges: People and their AI tools -> Agnes: signed-in requests; Agnes -> Postgres: app state; Agnes -> Identity provider: sign-in, group sync; Agnes -> AI model provider: chat turns via broker; Agnes -> Data sources and MCP servers you connect: extracts and live queries; Agnes -> Services of features you turn on: only while turned on
caption: Agnes and Postgres run inside your network; every other box is a destination outside it. The same image runs on the managed cloud and on your own servers. The full list of destinations, including image and package downloads, is in docs/on-prem-deployment.md, Appendix A.
```

**Identity and access.** Every request resolves to a person, their groups
(the seeded **Admin** group passes every check; **Everyone** holds all
accounts) and the grants those groups hold. A grant is a row *group,
resource type, resource*, so a new kind of resource needs no database
change. Directory memberships are tagged by source, so a sign-in sync never
removes a membership an admin added. Artifacts additionally keep direct
per-person grants.

**Agents act under a restricted identity.** An agent's effective access is
the owner's access intersected with its declared scope, recomputed on every
request; it never inherits the owner's admin rights. A shared chat runs
with the intersection of its live participants. A delegated sub-request
runs as the original person who asked, so row policies still bind to them.

**Access policies** are one SQL statement per table that Agnes substitutes
for the table on every server-side read, with the caller's email, id and
groups bound as parameters. A policy may be attached only to a table that
is not distributed (`query_mode='remote'` or `server_only=true`). For a
policied `local`/`materialized` server-only table, `agnes pull` fetches the
caller's own filtered slice once as a snapshot, size-capped; a later policy
or group change blocks the stale snapshot.

**The broker.** The sandbox gets short-lived tickets, not keys. Calls to
the AI model, Agnes's API and MCP, data-app control and git go through
broker routes; calls to Agnes are replayed in-process under a freshly
minted identity, so every permission check runs again. The model route
refuses a model the agent is not pinned to and stops at its monthly budget.

**Records.** The audit log, chat transcripts, uploaded and live sessions,
usage rollups, sync history, a priced ledger of every LLM call and a
snapshot of each agent run's scope. Every audit action is declared in a
catalog, and every route must declare an audit decision in
`src/audit_posture.py`: a cataloged action, or a documented exemption
(`exempt:<reason>`, for health probes and similar noise). A new endpoint
therefore cannot ship without an explicit, reviewable audit decision; an
exempt route is deliberately not audited.

**Anonymization** (`src/anonymization.py`) replaces URLs, then emails,
IBANs, national ids and phone numbers by pattern, then admin-supplied terms,
then persons and companies found by an entity detector. The pattern tiers
are deterministic; a name or company the detector misses is stored as
written.

**Memory mining.** Consent is stored per person. An admin starts a run
("Run memory mining" in the moderation queue at `/admin/studio/suggestions`,
or `POST /api/admin/memory-mining/run`); it creates PII-checked,
provenance-tagged proposals for opted-in people only. It belongs to the
earlier corporate-memory pipeline and does nothing while
`corporate_memory_v2` is on. Today the run creates one placeholder proposal
per opted-in person; richer extraction plugs in behind the same consent
gate.

### Setup note

| Control | Default | Where |
|---|---|---|
| Web chat (`chat`) | off | `/admin/server-config` |
| Access policies (`access_policies.enabled`) | off | `/admin/server-config` |
| Policy auto-snapshot cap (`access_policies.max_bytes_per_auto_snapshot`) | 10 GiB; `0` disables | `/admin/server-config` |
| Microsoft group sync (`auth.microsoft.group_sync_enabled`) | off | `/admin/server-config` |
| SharePoint connector, session analysis (`session_analysis`), usage leaderboard | off | `/admin/server-config` |
| Issue reports (`features.issue_reports_enabled`) | off; needs Postgres | `/admin/server-config` |
| Chat approvals, guardrails | on | `/admin/server-config` |
| Daily chat spend per person (`chat.daily_anthropic_spend_usd`) | 20 USD, reset at midnight UTC | `/admin/server-config` (applies after a restart) |
| Audit retention (`audit.retention_days`) | 365 | `instance.yaml` |
| Maintainer access (`maintainer_ops`) | off; turning it on applies after a restart, turning it off at once | `/admin/server-config` |
| Telegram notifications | not set up | operator step (bot token on the server) |

Notifications, live session telemetry and Okta/OpenID Connect sign-in need
the Postgres app-state backend, the standard setup. Warehouse cost guards
differ by engine: BigQuery estimates and caps scanned bytes before running;
Databricks caps returned bytes.

## Build on it {#build}

All REST calls take `Authorization: Bearer <your-token>` against
`https://<your-agnes>`.

### Complete example: a team that sees only its own cost centers

**Prerequisites.** You are an admin with the CLI signed in
(`agnes auth login --server https://<your-agnes>`), access policies are on,
the `invoices` table is registered and kept on the server
(`--server-only` or `query_mode='remote'`), it is in a data package, and
it has rows whose `cost_center` is `CC-100`. `$user_groups` holds the
caller's group *names*, so the group is named exactly after the cost
center.

```bash
agnes admin group create CC-100 --description "Cost center CC-100"
agnes admin group add-member CC-100 alice@example.com
agnes admin grant create CC-100 data_package <package-id> --requirement required

cat > policy.sql <<'EOF'
SELECT * EXCLUDE (email), md5(email) AS email
FROM invoices
WHERE list_contains($user_groups, cost_center)
EOF
agnes admin update-table invoices --policy @policy.sql --policy-note "Finance sees own cost centers"
agnes admin table-policy preview invoices --as alice@example.com
```

**Expected result.** The preview prints `Preview for invoices: N of M
row(s) visible`, where N is the number of `CC-100` rows, then the column
list and sample rows as Alice would see them, with `email` hashed.
`agnes admin grant list --group CC-100` shows the grant, and the
**Audit log** records the group, the grant and the policy change.

**Typical errors.**
- `access_policies_disabled` — the switch is off; turn on access policies
  in `/admin/server-config`.
- `access_policy_requires_undistributed` — the table is still copied to
  laptops; run `agnes admin update-table invoices --server-only` first.
- `0 of M row(s) visible` with a note — no group name equals a
  `cost_center` value (check spelling and case), or a mapping table the
  policy joins is empty. For many cost centers per person, join a mapping
  table instead of creating one group per cost center.

### Reference

```bash
agnes admin grant list --group CC-100
agnes admin table-policy show <table>
agnes admin activity --since 7d --result-class denied
curl -H "Authorization: Bearer <your-token>" \
  "https://<your-agnes>/api/admin/activity?since_minutes=1440&result_class=denied"
agnes notifications list --needs-you
agnes notifications read --all --updates
agnes telemetry enable
agnes telemetry status
agnes telemetry disable
agnes mark-private --session <id>
agnes agent update <slug> --budget 2000000
agnes query "SELECT COUNT(*) FROM agnes_sessions"
```

MCP tools for your own assistant: `notifications_list` and
`notification_mark_read`; admins also get `activity`, the Audit log
timeline.

## Extend it {#extend}

- **New resource types** join the group-and-grant model by registering a
  resource type, with no database migration (`docs/RBAC.md`).
- **Directory group sources.** Okta is the first adapter behind a shared
  refresh engine for directory groups.
- **Your own monitoring.** Structured JSON logs, a Prometheus `/metrics`
  endpoint and optional OpenTelemetry trace export.
- **Your own dashboards.** The `agnes-usage` tables (`agnes_sessions`,
  `agnes_turns`, `agnes_telemetry`, `agnes_audit`, `agnes_llm_calls`) can
  be queried and published like any data, for example as a live Artifact.

## What's next {#next}

*Designed, not available yet.*

- **Directory groups from Microsoft Entra and Google through the same
  engine as Okta**, read server-side with app-only access instead of a
  person's token.
- **One session store** for uploaded and live sessions.

## Learn more {#more}

- User guide at `/documentation`: *Privacy and your data*, *Admin guide:
  people, groups and access*, *Admin guide: setting up your instance*,
  *Sending your Claude Code and Codex sessions*, *Notifications*,
  *Troubleshooting and getting help* (reporting a problem).
- Every outbound destination: `docs/on-prem-deployment.md`, *Appendix A —
  What leaves your network*.
- The instance's privacy statement: `/privacy`.
- Related pages: [Chat with Agnes](/features/ask-agnes),
  [Company data and access](/features/company-data),
  [Company knowledge](/features/company-knowledge),
  [Agents that work for you](/features/agents),
  [Data apps](/features/data-apps),
  [Connect your own tools](/features/your-tools),
  [Agents that can pay](/features/agent-wallet),
  [Technical deep dive](/features/technical).
