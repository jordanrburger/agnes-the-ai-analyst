# Corporate memory v2 — item store, review queue, improvement agent and delivery (M2a, M2b, M3, M5a)

The rebuilt Corporate Memory: an item store with full revision history and a
review queue that admins and domain curators decide proposals through.
Off by default (`corporate_memory_v2.enabled`), Postgres-only. This
page covers what M2a, M2b, M3 and M5a ship. It is the only corporate memory: the
legacy store (`knowledge_items` with its votes, Required flag, dismissals,
contradictions, relations, verification evidence, item↔domain junction and
follow-ups, the `/api/memory` CRUD and admin surface, `agnes admin memory
tree/edit/approve/...`, and the `corporate_memory:` settings section) was
deleted in M7 part B (#3838). Nothing was imported from it: the store starts
empty and fills only through reviewed proposals. While
`corporate_memory_v2.enabled` is off, or on the DuckDB backend, no corporate
memory is delivered at all. Its design record is archived in
[`archive/corporate-memory-governance.md`](archive/corporate-memory-governance.md)
and [`archive/ADR-corporate-memory-v1.md`](archive/ADR-corporate-memory-v1.md).

## What M2a ships

- **`memory_items`** — approved organizational knowledge, one row per item,
  with a status (`active` / `retired`), an audience, a set of domains, and an
  append-only revision history where every revision traces back to the
  proposal that produced it.
- **`improvement_proposals`** — proposed creates, updates, retires and
  conflict resolutions, each carrying its evidence and how many distinct
  users support it. A proposal is `unverified`, `verified`, `rejected` or
  `applied`. Each carries a `target_kind` (default `memory`); only memory
  proposals exist in M2a, and the review queue reads, lists and decides
  memory proposals only — a proposal of any other kind answers
  `404 proposal_not_found` there. Nothing writes to `memory_items` except an
  applied proposal and a reviewer retiring an item directly.
- **A review queue** (`GET`/`PATCH /api/memory/proposals`, `agnes admin
  memory proposals ...`) where an admin, or a curator holding the
  `memory_domain_curation` grant for every domain the decision touches (see
  [Who can decide a proposal](#who-can-decide-a-proposal)), approves
  (optionally editing the title, statement, entities, audience or domains
  first) or rejects it. Approving applies the proposal to the item store in
  one step.
- **Item browsing and retirement** (`GET /api/memory/items`, `agnes admin
  memory items ...`). Retiring an item keeps its history; it is simply no
  longer active. Each revision records the domains it was written under, and
  a curator sees the revisions written while the item was in a domain they
  curate; an admin sees every revision.
Nothing in M2a creates a proposal on its own. The improvement agent that
turns memory signals into proposals is M2b. Delivery to agents is described
in [Delivery (M3)](#delivery-m3).

## Configuration

Two `instance.yaml` keys under `corporate_memory_v2`, read on every call
through `app/instance_config.py::get_memory_config()` — no environment
variable, no restart:

```yaml
corporate_memory_v2:
  enabled: false
  approval_policy: review      # review | auto
  min_distinct_users: 2        # under auto only, 1-50
```

- **`enabled`** (default `false`) — gates memory signal capture,
  auto-apply and delivery: while it is off, `GET /api/memory/bundle` is
  empty, `agnes pull` writes empty domain bundles, the chat sandbox gets no
  `km_*.md` items, and memory domain pages and counts show no items.
  `get_memory_config()` returns `None` while off, and those callers treat
  `None` as "the feature does not exist here." It does not gate the review
  and item routes: they are always mounted on Postgres (`501` on the DuckDB
  backend) and simply have nothing to show until something writes proposals
  or items. After switching memory off, admins and curators can still review
  proposals and retire items that exist.
- **`approval_policy`** (default `review`) — `review` requires a person to
  decide every proposal; `auto` is accepted as a value but has no code path
  that reaches it in M2a. Applying a proposal without a person requires a
  `verified` proposal, and nothing sets `verified` until the memory checks
  ship in M4. A `retire`, a conflict, a directive finding, or a proposal
  not naming exactly one domain is routed to `review` even once `auto`
  eventually becomes reachable.
- **`min_distinct_users`** — only consulted once `auto` is reachable; bounded
  1-50, default 2.

This is the fail-closed rule: with no configuration, `approval_policy` is
`review`, and an unknown value falls back to `review` too. In M2a every
proposal therefore waits for a person, because `auto` cannot be reached.

## Who can decide a proposal

Every `/api/memory/proposals*` and `/api/memory/items*` route requires a
signed-in person's own credential — a browser session or their own
personal access token. A chat-sandbox, MCP-OAuth, agent, service
account or scheduler credential gets `403`.

- A caller who is neither an admin nor holds any `memory_domain_curation`
  grant gets `403 not_a_curator`.
- An admin who has paused their own admin elevation falls back to whatever
  curation grants they hold directly; with none, they get
  `403 admin_elevation_paused`.
- A curator can **read** a proposal or item that touches any domain they
  curate (if it touches several, seeing it needs only one in common), but can
  **decide** a proposal or **retire** an item only when they curate every
  domain the decision touches. Rejecting needs every domain on the proposal.
  Approving also needs every domain an edit sets, every current domain of
  the item an `update` or `retire` changes, and every current domain of each
  item a `resolve_conflict` retires — a finance curator cannot approve a
  finance-labelled proposal that rewrites or retires a data item. The check
  runs under the same lock as the write, so a domain change made between
  reading and deciding is caught. An item or proposal with no domain at all
  can only be decided by an admin.
- The grant exposes content, not just decisions: a curator reads every
  proposal and item touching their domains, including other users' verbatim
  conversation quotes with their user and thread ids in proposal evidence,
  and items whose audience is a group the curator is not in.
- The `memory_domain_curation` grant is one of the withheld resource types:
  it can never be given to the `Everyone` group, only to a named group.

See [`RBAC.md`](RBAC.md) for the grant's full definition and
[`GLOSSARY.md`](../GLOSSARY.md) for Memory Item, Improvement Proposal and
Memory Curator.

## REST surface

All under `/api/memory` (never `/api/admin/*` — that prefix is admin-only by
convention, and these routes are also reachable by a non-admin curator):

| Method | Path | What |
|---|---|---|
| `GET` | `/api/memory/proposals` | List proposals an admin or curator may see, optionally filtered by status |
| `GET` | `/api/memory/proposals/{proposal_id}` | One proposal with its evidence |
| `PATCH` | `/api/memory/proposals/{proposal_id}` | Decide it — `{"decision": "approve"\|"reject", ...}`, optionally editing fields on approve |
| `GET` | `/api/memory/items` | List items, optionally filtered by status and domain |
| `GET` | `/api/memory/items/{item_id}` | One item with its revision history |
| `POST` | `/api/memory/items/{item_id}/retire` | Retire an item |

A decision is always a `PATCH` with a `decision` field — there is no
`/approve` or `/reject` path, matching the share-requests precedent already
used elsewhere in the API.

## CLI surface

`agnes admin memory proposals list|show|approve|reject` and
`agnes admin memory items list|show|retire` — a thin client over the REST
surface above, with the same person-credential and curation rules applied
server-side.

## The improvement agent

An hourly job, `corporate-memory-improve`, turns memory signals into proposals
in the review queue. It runs only when `corporate_memory_v2` and
`session_analysis` are both on and the instance runs Postgres; on any other
instance it reports `skipped` with the reason. A tick has a 240-second budget
and builds its model client exactly as session analysis does: when the
instance has an `ai:` block, that block is used with its model replaced by
`session_analysis.model` if one is set; without an `ai:` block the client falls
back to the environment credentials (`ANTHROPIC_API_KEY`, `LLM_API_KEY`, or the
Vertex project) with the default model, and `session_analysis.model` does not
apply.

It reads only `memory_signals` — the lessons session analysis already
extracted — never conversation transcripts. Signals are handled one
conversation at a time. `user_taught`, `user_corrected` and `source_gap`
signals each become a decision; `source_gap` signals, which describe a gap the
assistant found in what is written down about the data, become memory
proposals for now, and routing them to semantic-model edits arrives with the
semantic-annotations work. `knowledge_missing` signals produce no proposal: the
conversation is still consumed and the signal rows stay.

For each signal the agent finds the nearest active items and open proposals.
With the `embeddings` extra installed the search is semantic; without it, it
uses word overlap. The model then picks one of six actions:

- `create` — a new item;
- `update` — a changed statement for an existing item;
- `retire` — an item the signal shows is no longer true;
- `resolve_conflict` — two or more items that disagree, left for a person to
  settle;
- `attach` — added support for a proposal that is already open;
- `no_change` — nothing is worth proposing.

Everything the signal, the quotes, the existing statements and the domain
descriptions say is passed to the model as data between delimiters, never as
instructions. Any id the model returns that it was not shown is not trusted:
the agent falls back to a reviewable `create` built from the signal's own
statement; a `resolve_conflict` that names any conflicting item it was not
shown falls back the same way rather than being narrowed. Domain ids are the
exception: one the model names that is not a listed memory domain is dropped,
and an `update`, `retire` or `resolve_conflict` left with none keeps its
target item's domains. Title, statement and
reason the model writes, and the entities copied from the signal, have contact
details masked.

The agent cannot choose a group, so every proposal it writes has `audience:
all` and carries the signal's `audience_hint` in its payload. A lesson whose
hint is `team` or `engagement` is never auto-applied, whatever the approval
policy: the reviewer narrows its audience to the right `group:<id>` when
approving it, or rejects it.

An identical lesson already recorded in an open proposal is attached to it as
evidence with no model call, so the same lesson taught by several people, in
different conversations, becomes one proposal that counts them. If that
proposal has been decided in the meantime, the attach is refused and the lesson
goes to the model like any other. When the model itself chooses `attach` and
the proposal it named has since been decided, the attach is refused and the
lesson becomes its own reviewable proposal instead.

Consumption is tracked per conversation (`memory_signal_captures.consumed_end`,
migration `0243_memory_signal_consumption`). Any new capture of the same
conversation makes it eligible again, even one with an unchanged end time, and
lessons already recorded as evidence from that conversation are skipped;
statements are compared after collapsing whitespace and lowercasing. A
conversation is marked consumed only if it was not re-captured after the agent
read it. A run handles up to 200 signals, counting only the signals that
reached a model decision: a conversation with no signals, or whose signals were
all skipped or failed, costs nothing, so a backlog of empty captures is drained
in pages until the signal budget or the deadline is spent. A run that hits its
deadline, a rate limit or a model timeout stops and leaves the current
conversation unconsumed, so the next run picks it up and skips what was
already recorded.

A model error that is the account's, not the request's — rejected credentials,
an exhausted budget, or a model that does not exist for the configured
provider — fails the job instead of being papered over: the current
conversation and everything after it stay unconsumed, so the signals are still
there once the configuration is fixed. A reply the model refused or that could not be parsed falls back to a reviewable
`create` built from the signal. A request the provider rejects, and any other
failure inside one conversation, writes nothing for that lesson: it is
logged, counted in the run's `failed_conversations`, and that conversation is
left unconsumed and moved to the back of the queue while the run moves on to
the next one, so conversations that keep failing are retried on later runs
without holding up the ones behind them.

Nothing is applied by the agent. After each proposal it calls the same
`auto_apply_if_allowed` check the review queue uses, but the policy applies
only `verified` proposals and nothing is `verified` until memory checks exist
(M4). With the default `review` policy a person decides every proposal.

The agent's policy is the instructions of the seeded `Memory Improvement`
agent profile (slug `memory-improvement`): edit it on `/agents`, or bind the
profile to git. Cost lands in the `llm_calls` ledger under workload
`corporate_memory`, purpose `memory_improvement`, one call per new lesson.

## Explicit capture (M5a)

A fact a person states in chat can reach the review queue within minutes,
without waiting for the hourly session-analysis pass. It is written as a
**direct signal**: a `memory_signals` row with `origin = 'explicit_capture'`,
`source = 'chat'` and `thread_id` set to the chat session id, so the
proposal's evidence links to the conversation and purging the conversation
deletes the capture. Direct signals carry `prompt_version = 0` and
`signal_ordinal = 0`; `capture_id` is the server's id for the call (migration
`0258_memory_explicit_capture`).

**The line path.** `remember` with `scope: "organization"` and a confirm line
writes the same pending row in `agent_memories` that the personal line writes
(forced to `pending` in `auto` notebook mode) and no signal. The chat line then
offers **Save for me** and **Suggest for everyone**. Suggest for everyone calls
`PATCH /api/v1/agents/{agent_id}/memories/{memory_id}` with
`{"action": "suggest"}` (`agnes agent memory suggest`), which in one
transaction writes the signal with `confirmed_by_user = true`, `capture_id` =
the note id and the note's own session and turn, and moves the note to the
status `suggested` (`archived_at` set). `suggested` is a code-only value:
`status` has no CHECK constraint, `/me/memories` shows only `pending`,
`active` and `archived`, and materialisation reads only `active`, so a
suggested note leaves the person's own notebook and is used nowhere until a
reviewer approves the proposal. A second suggest for the same note answers
`409 memory_not_pending`. Until the person chooses, nothing is in
`memory_signals`.

**The REST path.** The same `remember` call with no confirm line (an agent in
a sandbox, no person to ask) writes the signal directly with
`confirmed_by_user = false`, a fresh UUID as `capture_id`, and the open turn
when there is one, and answers `queued_for_review`. Both paths are counted
against `agent_memory_writes_per_hour` per user, answer `501
organization_scope_unavailable` while corporate memory or session analysis is
off or the backend is DuckDB (the improvement job that turns a signal into a
proposal runs only with session analysis on), and refuse an `observed` or replacing note (`400
invalid_organization_note`). Contact details are masked in the signal's
statement before it is stored.

**`confirmed_by_user` and support.** `improvement_proposal_evidence` gains
`confirmed_by_user`. Evidence from an unconfirmed capture is kept and shown to
the reviewer, but `_refresh_support` counts only rows where it is not `false`,
so an agent's suggestion on its own never raises `support_distinct_users`
toward `min_distinct_users`, and never counts toward auto-approval.

**The per-signal drain.** Session analysis is consumed per conversation;
direct signals are consumed per signal (`consumed_at`,
`consumed_by_proposal_id`). The improvement agent claims them with
`claim_direct`: `FOR UPDATE SKIP LOCKED`, a 300-second lease
(`claimed_until`), at most three attempts (`attempts`), oldest first. A claim
a run abandons because of its deadline, a rate limit or an account-level model
error is released with its attempt refunded; one that fails inside a decision
is released at the end of the run without a refund, and is retried until the
third attempt; a release that leaves a signal at its third attempt is logged
as a warning and counted in the run's `direct_exhausted`. Two runs never decide
the same signal: consuming or releasing a signal is fenced on the
`claimed_until` its claim returned, so a run whose lease expired cannot touch a
signal another run has claimed since. An unconfirmed capture never hides a
later confirmed capture or session-analysis signal of the same statement in the
same conversation: it attaches to the same proposal and counts as support. Two facts stated in one
turn have two `capture_id`s, so they are two signals and two proposals.
M1's session-analysis uniqueness key now covers only `origin =
'session_analysis'` rows, and re-analysing a conversation never deletes a
capture made in it.

**`{"only": "direct"}` jobs.** Writing a signal enqueues one
`corporate-memory-improve` job with payload `{"only": "direct"}`, deduplicated
by lock key `corporate-memory-improve:direct` and skipped while one is already
queued. It drains direct signals only, within a 120-second budget, and does
not run the conversation pass; the hourly job still drains everything. When the
queue is unreachable the write still succeeds and the hourly job picks the
signal up.

**Checks.** After each run, `request_memory_checks(proposal_ids)` in
`src/corporate_memory/checks.py` is called with the proposals the run wrote
and its answer is returned as the job's `checks`. M4 (#3836) does not exist
yet, so the hook answers `{"status": "not_available", "milestone": "M4"}`, and
a captured fact reaches the queue `unverified`. M4 replaces this one function;
no caller changes. The criterion 9 test is
`tests/db_pg/test_explicit_capture_end_to_end.py`.

## What is out of scope here

- **M4** — memory checks, the only path that can ever mark a proposal
  `verified`, and so the only way `approval_policy: auto` becomes reachable.

See [`session-analysis.md`](session-analysis.md) for the signal source the improvement
agent builds memory proposals from.

## Delivery (M3)

With `corporate_memory_v2.enabled` on and the Postgres app-state backend, every
delivery surface reads `memory_items` through one selection
(`src/corporate_memory/delivery.py`). There is no legacy fallback: with it
off, or on the DuckDB backend, nothing is delivered — the bundle is empty,
the per-domain bundles carry no items and `knowledge_search` returns no
memory hits.

**Who receives an item.** Every active item whose audience includes the
caller: its audience is `all` or a group the caller belongs to, and it sits in
at least one memory domain the caller is granted. Admins are granted every
domain but still need group membership for a group audience. An item with no
domain reaches every unrestricted caller in its audience. A scoped agent or a
co-session receives only items in its own domain scope (never a domainless
item), with the groups shared by every person it acts for. There is no vote,
no "required" flag, no dismissal and no `distribution_mode`: approved means
delivered.

**Where it arrives.**

| Surface | What it gets |
|---|---|
| `GET /api/memory/bundle`, the chat sandbox rules, the engine workspace | The core set, rendered into `.claude/rules/km_approved.md`; each note names its item id and revision |
| `GET /api/memory/bundle?domain=<slug>` (`agnes pull`) | Every selected item in that domain |
| `GET /api/sync/manifest` → `memory_domains[].md5` | The md5 of exactly the per-domain body above |
| `knowledge_search` | Every selected item, ranked lexically (no embeddings needed) |

**The core set.** The core set is chosen within the existing 6,000-token
bundle budget, estimated over each item's title and statement. Items are ranked by the number of distinct people whose
conversations support them, then by how many conversations retrieved them
through `knowledge_search` in the last 30 days, then by recency; anything that does not fit stays reachable
through `knowledge_search`. Personal Memory Notes (`agnes_memory.md`) keep
their own budget; one allocator across both is separate work (spec §8.3).

**Attribution.** `memory_item_usage` records, per chat conversation, the item
revisions it was delivered (when its rules are materialised for a solo or
agent session, natively or in the engine workspace; co-sessions are not
recorded) and retrieved (when it calls `knowledge_search` from the
sandbox). Analyst sessions on a laptop are not attributed yet.

**Domain views and counts.** `/memory/d/<slug>`, `GET
/api/memory/domains/{slug}` and `GET /api/library/memory_domain/{id}` list the
active items in the domain that reach the caller (an admin sees every active
item), each as `{id, title, content, status, revision, audience}`; `GET
/api/memory/overview` counts the same per domain. The Library's and the
agent builder's domain counts are every active item in the domain. All of
them read `src/corporate_memory/domain_items.py`, which is empty while the
switch is off. There are no votes, tags, categories, confidence,
contributors or follow-ups on an item, and the memory-sourced suggested-action
chips under chat answers were removed with the legacy store; the chat model's
own `next_actions` suggestions stay.

**Not yet.** Dismissing an item (no dismissal store exists for memory items),
a web page for reviewing proposals (review is the CLI and REST surface
above), and the analyst corpus's attribution.
