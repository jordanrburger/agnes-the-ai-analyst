# Corporate memory v2 — item store and review queue (M2a)

The rebuilt Corporate Memory: an item store with full revision history and a
review queue that admins and domain curators decide proposals through.
Off by default (`corporate_memory_v2.enabled`), Postgres-only. This
page covers what M2a ships. Nothing is imported from the legacy
corporate-memory store (knowledge items, duplicate candidates, the
`/api/memory` admin surface, `agnes admin memory tree/edit/approve/...`): the
new store starts empty and fills only through reviewed proposals. Turning
`corporate_memory_v2.enabled` on stops the legacy jobs, and the legacy store
is deleted in the clean-up right after M2.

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

- **`enabled`** (default `false`) — gates memory signal capture and
  auto-apply.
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

## What is out of scope here

- **M2b** — the improvement agent: grouping memory signals, retrieving the
  nearest items and open proposals, the LLM decision itself, and attaching
  new evidence to an open proposal instead of creating a duplicate.
- **M4** — memory checks, the only path that can ever mark a proposal
  `verified`, and so the only way `approval_policy: auto` becomes reachable.

See [`session-analysis.md`](session-analysis.md) for the signal source memory
proposals will eventually be built from.

## Delivery (M3)

With `corporate_memory_v2.enabled` on and the Postgres app-state backend, every
delivery surface reads `memory_items` through one selection
(`src/corporate_memory/delivery.py`); with it off, or on the DuckDB backend,
they read the legacy store exactly as before.

**Who receives an item.** Every active item whose audience includes the
caller: its audience is `all` or a group the caller belongs to, and it sits in
at least one memory domain the caller is granted. Admins are granted every
domain but still need group membership for a group audience. An item with no
domain reaches every unrestricted caller in its audience. A scoped agent or a
co-session receives only items in its own domain scope (never a domainless
item), with the groups shared by every person it acts for. There is no vote,
no "required" flag and no `distribution_mode` on this path: approved means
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
conversations support them, then by how many conversations used them in the
last 30 days, then by recency; anything that does not fit stays reachable
through `knowledge_search`. Personal Memory Notes (`agnes_memory.md`) keep
their own budget; one allocator across both is separate work (spec §8.3).

**Attribution.** `memory_item_usage` records, per chat conversation, the item
revisions it was delivered (when its rules are materialised for a solo or
agent session, natively or in the engine workspace; co-sessions are not
recorded) and retrieved (when it calls `knowledge_search` from the
sandbox). Analyst sessions on a laptop are not attributed yet.

**Not in M3.** Dismissing an item (no dismissal store exists yet for memory
items), the user-facing `/memory` view, Library and overview counts, and the
analyst corpus's attribution arrive with M6.
