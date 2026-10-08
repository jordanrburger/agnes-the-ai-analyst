# Corporate memory v2 — item store, review queue and improvement agent (M2a, M2b)

The rebuilt Corporate Memory: an item store with full revision history and a
review queue that admins and domain curators decide proposals through.
Off by default (`corporate_memory_v2.enabled`), Postgres-only. This
page covers what M2a and M2b ship. The legacy corporate-memory pipeline (knowledge
items, duplicate candidates, the `/api/memory` admin surface, `agnes admin
memory tree/edit/approve/...`) keeps running unchanged until the project
cuts over to the new store — nothing here replaces it yet.

## What M2a ships

- **`memory_items`** — approved organizational knowledge, one row per item,
  with a status (`active` / `retired`), an audience, a set of domains, and an
  append-only revision history where every revision traces back to the
  proposal that produced it. The one exception is an item the legacy import
  creates directly: it has `provenance="legacy"` and no proposal.
- **`improvement_proposals`** — proposed creates, updates, retires and
  conflict resolutions, each carrying its evidence and how many distinct
  users support it. A proposal is `unverified`, `verified`, `rejected` or
  `applied`. Each carries a `target_kind` (default `memory`); only memory
  proposals exist in M2a, and the review queue reads, lists and decides
  memory proposals only — a proposal of any other kind answers
  `404 proposal_not_found` there. Nothing writes to `memory_items` except an applied
  proposal, a reviewer retiring an item directly, and the legacy import
  (which inserts items that do not exist yet and retires an unrevised
  imported item whose legacy source was withdrawn).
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
- **An hourly legacy import job** (`corporate-memory-import`, Postgres-only,
  only scheduled while `corporate_memory_v2.enabled` is on) that copies approved, non-personal
  legacy knowledge items into `memory_items`, keeping their ids. Pending,
  rejected and personal legacy items are never imported, and a legacy item
  already imported is skipped on every later run — the import is safe to run
  repeatedly. See [The legacy import](#the-legacy-import) for what it copies
  and what it does not keep in step.

Nothing in M2a creates a proposal on its own. The improvement agent that
turns memory signals into proposals is M2b; nothing is delivered to agents
from `memory_items` until M3 wires up selection and retrieval. Until then
this store only accumulates history that M2b and M3 will build on.

## The legacy import

The import is a one-way, insert-once copy, not a sync:

- **Audience.** A legacy item with no audience or `all` becomes `all`; one
  with a well-formed `group:<name>` keeps it. Any other audience is never
  widened to `all`: the item is skipped and counted as
  `skipped_unknown_audience`, so an admin can fix it at the source.
- **Text.** The title is normalized to single spaces; the statement is kept
  verbatim apart from leading and trailing whitespace, so line breaks, lists
  and SQL blocks survive. An item with no content uses its title as the
  statement. The same rule holds when a reviewer edits a proposal's
  statement.
- **Withdrawn sources.** On every run, an imported item that no proposal has
  touched yet (still at revision 1, still active, `provenance="legacy"`) is
  retired when its legacy source is no longer approved, has become personal,
  or no longer exists. The count is reported as `retired_out_of_sync`. An
  item a proposal has revised, an item from any other provenance, and an
  item already retired are never touched.
  An imported item the import retired because its legacy source was
  revoked, rejected, made personal or deleted stays retired even if the
  legacy item is approved again later: the import only inserts ids it has
  not seen.
- **Edits are not copied.** A change to a legacy item's title, content,
  audience or domains after it was imported does not reach the imported
  item. Closing that gap — a final reconciliation, or freezing edits to the
  legacy store — is a prerequisite of the M3 cutover, before agents read
  from `memory_items`.

Each run reports `imported`, `skipped_existing`, `skipped_personal`,
`skipped_unknown_audience` and `retired_out_of_sync`.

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

- **`enabled`** (default `false`) — gates the hourly legacy import job and
  its scheduler row, memory signal capture, and auto-apply.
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
shown falls back the same way rather than being narrowed. Title, statement and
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
migration `0230_memory_signal_consumption`). Any new capture of the same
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

## What is out of scope here

- **M3** — delivery: selecting items for an agent, building per-domain
  bundles, and `knowledge_search` reading from `memory_items`.
- **M4** — memory checks, the only path that can ever mark a proposal
  `verified`, and so the only way `approval_policy: auto` becomes reachable.

See [`session-analysis.md`](session-analysis.md) for the signal source the improvement
agent builds memory proposals from.
