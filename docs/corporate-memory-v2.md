# Corporate memory v2 — item store, review queue, improvement agent, delivery, memory checks and re-checks (M2a–M6)

The rebuilt Corporate Memory: an item store with full revision history and a
review queue that admins and domain curators decide proposals through.
Off by default (`corporate_memory_v2.enabled`), Postgres-only. This
page covers what M2a, M2b, M3, M4, M5a and M5b ship. It is the only corporate memory: the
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
  with a status (`active` / `retired`), a Memory Scope (`scope`: `all` or
  `group:<group id>`; `audience` is its deprecated name), a set of domains, and an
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
  (optionally editing the title, statement, entities, scope or domains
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
  auto_audience_hints: [org-wide]  # under auto only: org-wide and/or team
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
  decide every proposal; `auto` applies a `verified` `create` or `update`
  proposal that meets the policy without a person (see
  [Memory checks](#memory-checks-m4)). Only the memory checks set `verified`,
  so under `auto` a proposal no check has verified still waits for a person. A
  `retire`, a directive finding, or a proposal not naming exactly one domain is
  routed to `review` under `auto` too, and so is a conflict, except on the
  owner path: a `verified` conflict that names one domain, reaches everyone and
  whose newer statement is the confirmed own words of a Decision Owner of every
  contradicted item's domain and of the proposal's own domain
  (`src/corporate_memory/conflict_owner.py`, `policy._owner_resolves`). So is an `update` the
  improvement agent wrote before it filed contradictions as `resolve_conflict`
  (one without `conflict_aware` in its payload): it may be a contradiction, so
  it always waits for a person, on the trusted-upstream path as well.
  An `update` takes the owner path too, without `min_distinct_users`: a
  `verified` update that names no `conflict_item_ids`, names one of the domains
  its item is already in, reaches everyone, and whose statement is, word for
  word, a confirmed organization Memory Note (origin `explicit_capture`) by a
  Decision Owner of every domain of the item it revises, applies with that
  owner as the decider (`conflict_owner.decision_owner`). `decided_as` is
  `policy` and the audit row names the owner as `resolving_author`, as for a
  conflict. An item report or open-question answer never puts an `update` on
  the owner path, an `update` naming `conflict_item_ids` never takes it (it
  would revise its target without retiring the other items), and neither do
  `retire` and `create`.
  `auto` never widens an item: an `update` or `resolve_conflict` whose scope
  would reach more people than the item it revises (a `group:` item proposed
  for `all`, or for another group) always waits for a person. The improvement
  agent proposes an update in the scope its item already has, so a widening is
  only ever a reviewer's edit, and only an admin may approve one
  (`403 widening_needs_admin`); a curator approves the same proposal with the
  item's own scope. The decision's audit row records `widened_from`.

  **Audience hints.** On the support path (verified, `min_distinct_users`,
  one domain, no conflict items) a proposal also needs an audience hint that
  `auto_audience_hints` allows, or none (`policy._auto_hint`). The default
  allows `org-wide` only; an admin who adds `team` lets team-hinted knowledge
  apply too. `personal`, a legacy `engagement` hint and any unknown hint never
  apply automatically, whatever the key says. The hint never changes scope:
  a team-hinted create applies with the scope its proposal carries (`all` for
  everything the agent writes), and the widening rule above still holds. The
  owner path and the trusted-upstream path keep requiring `org-wide` or no
  hint. Allowing `team` also lets through a lesson whose hint the signal pass
  could not read, because `FALLBACK_AUDIENCE` records it as `team`.

  **Re-checking waiting proposals.** A proposal is offered to the policy when
  its check finishes and when the improvement agent writes it. Every memory
  check tick (every 10 minutes) also offers it again: the tick runs
  `review.sweep_verified()` over open `verified` memory proposals, oldest
  first, looking at up to 500 and applying at most 20 a pass. Each pass
  continues after the last proposal the previous pass looked at and starts
  again from the oldest once it reaches the newest, so proposals the policy
  keeps declining never hide newer ones; the position lives in the worker's
  memory and a restart starts again from the oldest. A proposal
  verified before an admin switched to `auto`, lowered `min_distinct_users`
  or allowed `team` applies on a coming tick. `policy_decision` stays the
  only decider: under `review` the sweep applies nothing (it does not even
  read the queue unless `auto` or `trust_upstream_approval` is on), and it
  runs no checks and makes no model calls. Every automatic apply, from the
  sweep, a finished check or the improvement agent, writes a
  `memory.proposal_decide` audit row with `decided_as: policy` (and
  `resolving_author` on the owner path). The tick's stats report
  `auto_applied`.

  **Settling proposals the checks show no gain for** (the
  `memory_settle_unproven` switch, `corporate_memory_v2.settle_unproven`,
  default `false`; only under `auto`). A proposal whose checks end `no_lift`
  normally waits for a person. With the switch on:
  - *Already known.* A `create` whose checks pass every answer without the
    item (baseline rate 1.0) and do no better with it is rejected by policy:
    `decided_by` is empty, `policy_decision` is `auto`, the decision note says
    it was closed as already known, and an audit row
    `memory.proposal_decide` carries `reason: already_known` with the
    evaluation, both rates and `stopped_early`. The evaluation, its runs and
    the proposal's evidence stay. A check that stopped early
    closes it the same way once every attempt without the
    item ran and answered right, even when the runs with it did not finish; the
    candidate rate is then empty and the decision note says the check stopped
    before those runs finished. An `update`, `resolve_conflict` or `retire`, a conflict,
    an `admin_only` proposal and a baseline below 1.0 all still wait for a
    person.
  - *Both arms fail.* When every answer fails with and without the change
    (both rates 0), the evaluation closes as `checks_redrafted`, the checks
    the runner drafted are retired and the proposal goes back to the queue;
    its next evaluation drafts new checks. If the redrafted checks fail both
    arms again, or the proposal has a check a person wrote, it closes as
    `unproven` and waits for a person, shown as "checks could not show this
    helps". A statement edit starts the history over.
  Any action can be redrafted; only a `create` is ever closed. With the
  switch off or under `review`, both cases end `no_lift` as before.
- **`min_distinct_users`** — consulted under `auto` only; bounded 1-50,
  default 2.
- **`auto_audience_hints`** — consulted under `auto` only; a list from
  `org-wide` and `team`, default `[org-wide]`. An empty list, or one naming
  no known hint, means the default. Editable in `/admin/server-config`
  (Corporate memory → Knowledge applied automatically);
  `POST /api/admin/server-config` refuses any other value with HTTP 422.

This is the fail-closed rule: with no configuration, `approval_policy` is
`review`, and an unknown value falls back to `review` too, so every proposal
waits for a person until an admin opts in to `auto`.

Four more keys, `check_daily_budget_usd`, `check_runs_per_arm`,
`check_margin` and `check_parallel_attempts`, tune the memory checks; they are described under
[Memory checks](#memory-checks-m4) and in `CONFIGURATION.md`.
`model` picks the memory pipeline's model; see
[The improvement agent](#the-improvement-agent).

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
  and items whose scope is a group the curator is not in.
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

`agnes admin memory proposals list|show|approve|reject|edit` and
`agnes admin memory items list|show|retire` — a thin client over the REST
surface above, with the same person-credential and curation rules applied
server-side.

## The improvement agent

An hourly job, `corporate-memory-improve`, turns memory signals into proposals
in the review queue. It runs only when `corporate_memory_v2` and
`session_analysis` are both on and the instance runs Postgres; on any other
instance it reports `skipped` with the reason. A tick has a 240-second budget.

The improvement agent, the signal pass that drafts each signal and the drafting
of memory checks share one model, `corporate_memory_v2.model`, editable in
`/admin/server-config` and read on every run. The client is the instance's
`ai:` block with that model in place, or the environment credentials
(`ANTHROPIC_API_KEY`, `LLM_API_KEY`, or the Vertex project) when there is no
`ai:` block. Left blank, it is `claude-haiku-5-5` on Anthropic and Vertex, the
model every criterion-2 corpus run was measured on. If the provider reports
that model not found or not permitted (a Vertex project that hasn't enabled
Haiku 5.5, for instance), the run falls back to `session_analysis.model`, then
`ai.model`, and logs a warning. With an OpenAI-compatible provider, a blank key
keeps using `session_analysis.model`, then `ai.model`. Session facet extraction
itself stays on `session_analysis.model`. The routing table is in `docs/llm-routing.md`.

It reads only `memory_signals` — the lessons session analysis already
extracted — never conversation transcripts. Signals are handled one
conversation at a time. `user_taught`, `user_corrected` and `source_gap`
signals each become a decision. A `source_gap` signal describes a gap the
assistant found in what is written down about the data. When one of its
entities names a dataset, field, metric or glossary term of a valid semantic
model, and none names a registered table no semantic model covers, the fix
belongs in that model, so the agent holds the signal and opens no memory
proposal; routing it to a semantic-model edit arrives with the
semantic-annotations work, and the run counts these in `held_source_gaps`. A
source gap about a table no semantic model covers still becomes a memory
proposal, the stopgap. `knowledge_missing` signals produce no proposal. In both
held cases the conversation is still consumed and the signal rows stay.

For each signal the agent finds the nearest active items and open proposals.
With the `embeddings` extra installed the search is semantic; without it, it
uses word overlap. Before the model is asked, the signal is also compared with
rejected proposals (ruling D5 in #3877: a rejected lesson does not return). The
1,000 most recently decided rejected memory proposals are candidates, with no
age limit; a lesson rejected longer ago than that can return. A rejected
proposal matches when it is the same lesson: a cosine of at least 0.80 with
embeddings (`SAME_LESSON_EMBEDDING`), or a word-overlap score of at least 0.30
without them (`SAME_LESSON_LEXICAL`). Both floors were set on bge-small, where
reworded lessons scored 0.83–0.91 and different lessons about the same table
0.67–0.75; word overlap catches light rewording only (paraphrases scored
0.22–0.36, different lessons 0.06–0.18). An active item or open proposal that
is closer to the signal than the rejected proposal wins, so an ordinary update
to an item is never blocked. A matching signal is not proposed: it is recorded
as evidence on the rejected proposal, its conversation is consumed and linked
to that proposal, the run counts it in `matched_rejected`, and the log names it
`matches_rejected:<proposal id>`. Source gaps are treated the same way.

A rejected lesson is reopened when at least two people (`REOPEN_MIN_NEW_USERS`)
who are not in its evidence from before the rejection teach it in
conversations that ended after it, and whose evidence is not withdrawn; a
conversation with no recorded end never counts. The signal that reaches that
count is not recorded on the rejected proposal: it goes to the model like any
other, so a decision that fails is retried on the next run, and a
proposal it creates carries `reopens_proposal_id` and a reason that names the
rejected proposal, its rejection date and the reviewer's note. A re-extraction
of conversations held before the rejection never reopens it. The rejected
proposal then stops being a candidate; if the new proposal is rejected too, it
takes its place. A deliberate suggestion, a capture the user confirmed
(**Suggest for everyone**) or a Kai note approved upstream, reopens a matching
rejected lesson at once, with the same reason, because the person suggesting it
was promised a reviewer would see it.

The model then picks one of six actions:

- `create` — a new item;
- `update` — a changed statement for an existing item that was right when
  written: the signal adds to it, narrows it, or says it has changed since;
- `retire` — an item the signal shows is no longer true;
- `resolve_conflict` — the signal says an existing item is wrong, left for a
  person to settle. The proposal targets the contradicted item and carries the
  signal's statement and evidence; approving it gives the item that statement
  and retires any other item making the same claim (`conflict_item_ids`),
  rejecting it keeps the item. It applies automatically only on the owner path
  described under `approval_policy`, and a single contradicted item is enough;
- `attach` — added support for a proposal that is already open;
- `no_change` — nothing is worth proposing.

A `resolve_conflict` whose target and normalised statement match an open
conflict proposal joins it as evidence instead of opening a second proposal
and a second decision request, when both name the same domains and scope and
the new one names no contradicted item the open one lacks
(`_Run._joined_conflict`). A decision owner's own words never join a conflict
proposal whose statement someone else wrote when that proposal could take the
owner path with them as its author, here or through the same-statement shortcut
(`_Run._withholds_owner_path`, `conflict_owner.could_settle`): they open a
proposal of their own, so the owner path stays open to them. Where the owner
path is closed anyway, such as a proposal naming two domains, they join.

A contradiction or an `update` drawn from a confirmed Memory Note (origin
`explicit_capture`) carries the note's statement word for word when its author
could settle it through the owner path, whatever wording the model chose
(`_Run._in_owner_words`). The model still picks the action, target, domains and
title. Without this, a model that rephrased a Decision Owner's correction
closed the owner path, which counts only the words the owner confirmed. A note
that does not fit the statement limits below, or that needed contact details
masked, is not the owner's words word for word, so it keeps the model's
wording and the owner path stays closed. Item reports and open-question
answers keep the model's wording: they are written in reply to an item or a
question ("No, it is fourteen days"), so they need not stand on their own as a
memory statement. Anyone else's statement keeps the model's wording too, so
two people reporting the same correction in different words still join one
proposal.

Every decision also says whether its statement is a `rule` (what a later
assistant must know or do) or a `finding` (a defect, a bug or a missing record
that gives no rule to follow). A statement is one sentence, two at most, under
40 words; a longer one is cut at the last whole sentence that fits, and a
single over-long sentence is cut at 40 words and ends with an ellipsis. For a
`source_gap` signal the statement is the rule a later assistant must follow
because of the gap, such as which field to use or which rows to exclude, never
the finding itself, which stays on the signal as evidence. A `finding` opens no
proposal, whatever action came with it: the signal is consumed and kept, and
the run counts it in `held_findings`. A `source_gap` signal joins an open proposal
with the same evidence without a model call only when that proposal states a
rule (its payload says `statement_kind: rule`); otherwise it goes to the model,
and one the
model cannot decide (an unusable reply, an id it was not shown, a closed attach
target) is held as a finding rather than proposed as written.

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

Memory domains are audiences, not topics: an item reaches everyone a domain
it names is shared with, so each extra domain widens delivery and adds that
domain's curators as reviewers. The model is shown, for each domain, the groups
it is shared with (`everyone` for an everyone-scoped grant), and, for the
signal, the non-system groups of the person who taught it. It is told to
choose by who will ask the questions the knowledge answers, and to name one
domain: the team's domain when the knowledge is one team's own procedure,
approval rule, code or internal measure, or how the records it keeps are
loaded, refreshed, counted or read (its logs, snapshots, stock or shift
counts), even when it mentions data the whole organisation uses; the one
shared with everyone only when people across most teams will ask what it
answers (what a headline figure such as revenue means or how it is counted);
and a second only when two specific teams will ask and nobody else should
receive it. Domain
descriptions that say what each team owns sharpen the choice. Domains
shared with no group are not offered at all, so a domain the model names that
no one receives is dropped like an unknown id.

Every proposal carries the signal's `audience_hint` in its payload
(`org-wide`, `team` or `personal`; signals captured before 2026-10 may also
carry `engagement`, which is treated like `team` except that it is never
auto-applied). Without the `memory_team_hint_scope` switch and without
`knowledge_groups`, every proposal the agent writes has `scope: all`. A lesson
whose hint is not `org-wide` waits for a reviewer, unless the admin has added
`team` to `auto_audience_hints` and the hint is `team`; a `personal` hint
always waits. The reviewer narrows its scope to the right `group:<id>` when
approving it, or rejects it.

**Team hints (`memory_team_hint_scope`).** With the switch on and no
`knowledge_groups` listed, a `team`-hinted memory proposal is scoped to its
author's groups, leaving out system groups and any group every active person
belongs to (`knowledge_scope.team_scope`). One group: `scope: group:<id>` and
`team_hint_group`. None: `scope: all`. Several: the agent writes it held
(`scope_held`, `team_hint_choices`), and `team_pick.pick_team` then picks a
group when the choice is safe: the proposal has one domain, exactly one of the
choices holds a group grant on that domain (an everyone grant does not count),
the group still exists, and every person whose live evidence backs the
proposal is an active member of it. It sets `scope: group:<id>`, writes
`team_hint_group` with `rule: domain_group`, the domain and a `reason`
(returned by `/api/memory/proposals` as `team_hint_group.reason` and shown in
Review), replaces the held sentence in the payload `reason`, and clears
`scope_held`, all under the proposal's row lock. Only a `drafted` or
`verified` proposal is picked. A `verified` one goes back to `drafted`, so its
checks run again for the group: a check reads the memory of the proposal's
scope (`check_sessions.check_audience`), so a verdict for `all` says nothing
about the group's own items. Once a proposal is scoped to a group,
`policy.counted_support` counts the team-hinted evidence it holds, and the
agent matches a later identical lesson from an author whose choices include
that group (`AuthorScope.matching_scopes`), so the evidence attaches instead
of starting a second proposal. Delivery still requires the
domain grant, so the picked group's members reach it only through that grant:
the pick never reaches anyone the domain did not already admit, and never
anyone outside a group the author is in. When no single group fits, a person
chooses. The pick runs when the agent writes or attaches to a proposal, and
on every `review.sweep_verified()` pass for the verified proposals the sweep
looks at, so proposals that were already waiting are picked on the next check
tick and checked again for their group (the sweep runs only under
`approval_policy: auto` or `trust_upstream_approval`; under `review` they keep
waiting for a person). The approval policy still decides: a picked
proposal applies automatically only when `auto_audience_hints` allows `team`.

An identical lesson already recorded in an open proposal is attached to it as
evidence with no model call, so the same lesson taught by several people, in
different conversations, becomes one proposal that counts them. If that
proposal has been decided in the meantime, the attach is refused and the lesson
goes to the model like any other. When the model itself chooses `attach` and
the proposal it named has since been decided, the attach is refused and the
lesson becomes its own reviewable proposal instead.

A lesson the model decides to
`create` is first offered to the nearest open `create` proposals with exactly
the same domains and scope (at most three of the candidates the model already
saw; one with running checks, a conflict, a reopened rejection or upstream
approval is left out). One more model call
(`src/corporate_memory/proposal_combine.py`, purpose
`memory_improvement_combine`) decides whether the lesson is about the same task
or subject, for example a caveat to a recipe, and writes one statement that
keeps every fact of both, three sentences and 70 words at most; a reply that
names no shown proposal or would need a longer statement opens a new proposal
as before. A combination rewrites the open proposal's statement, adds the
lesson's evidence and entities, retires the checks drafted for the old
statement and requeues it, and the run counts it as `combined`. Reviewers
merge two waiting proposals of one domain and scope with
`POST /api/memory/proposals/{id}/merge`: the other proposal closes with status
`merged` and `merged_into`, so it never reaches an approval or delivery.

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

Each conversation signal also records its own consumption: when a
conversation is marked consumed, every one of its signals gets `consumed_at`,
and `consumed_by_proposal_id` names the proposal the lesson created or
attached to (empty when the decision was `no_change` or the lesson was
skipped). Migration `0296_memory_signal_consumption` backfills both for
conversations consumed before that release, linking the proposal whose
evidence from the same conversation has the same statement. The agent reads
only the unconsumed signals of a conversation.

That record is what carries consumption across a signals prompt-version change
(Session Analysis v2 spec, slice SA2-6). A new version re-extracts every
conversation, and its capture replaces the older version's signals. A new
signal whose kind and subject (compared after collapsing whitespace and
lowercasing) match a consumed signal of an older version of the same
conversation, at the same conversation end, is written consumed, with the
older signal's `consumed_by_proposal_id`. A conversation that has grown since
its older capture carries nothing: a later turn may correct a lesson under the
same subject, so all of its signals go to the agent, which skips the
statements already recorded as evidence. A lesson already proposed, or rejected, therefore
does not return as new, and no model call is spent on it. Signals the new
prompt finds that the old one did not stay unconsumed, and the conversation is
offered to the agent for those alone. When every new signal matches, the
capture is written consumed and the agent never reads it. The match is exact
on the normalized subject. A reworded subject is not matched and reaches the
agent like a new lesson.
Any new signal that matches an older one, consumed or not, also keeps the
older signal's `created_at`, so an Open Knowledge Question's first-seen date
survives the re-extraction.

**Evidence a new prompt version no longer supports.** The same re-read also
settles the proposal evidence the older signals contributed, inside the
capture's own transaction (`reconcile_superseded` in
`src/corporate_memory/withdrawal.py`, called from
`replace_for_conversation`). It looks only at `signal` evidence of the
re-read conversation, at the same conversation end or an earlier one (below);
promotion evidence is left alone.
For each older signal being replaced:

- a new signal matches it by the rule above (kind and normalized subject), or
  has the same normalized statement (a signal of the old kind first, then
  one of any kind): the evidence row is
  **re-pointed** in place to the new signal's statement, quote, kind and
  attribution, so the proposal keeps its support and the agent's
  already-recorded check sees the new wording. If the proposal already holds
  that new evidence, the old row is withdrawn as a duplicate, and the holding
  row is restored when it had been withdrawn earlier;
- nothing matches: the evidence row is **withdrawn** (`withdrawn_at`), and it
  stops counting toward `support_distinct_users` and `min_distinct_users`.

Support is recounted for every proposal touched, and each active item a
withdrawal reached is assessed by the same rules as a deleted Kai note below:
a **retire** proposal when no revision keeps live evidence, an **update**
back to the last supported revision, or a recheck. Nothing retires an item by
itself, a rejected proposal stays rejected, and a source gap stays on the
Source gaps tab. Each proposal touched writes one `memory.evidence_superseded`
audit row with how many rows were withdrawn and re-pointed, and the proposal's
evidence history shows the withdrawal. A row that would be withdrawn is kept live instead when the
conversation still contains its `evidence_quote` word for word, compared after
collapsing whitespace, ignoring case and redacting contact details as capture
does. It reads every message of the conversation rather than the excerpt the
signal pass read, keeps the signal pass's role rule (a `user_taught` or
`user_corrected` quote counts only in a user turn, so an assistant echoing the
words does not), and needs the quote to be at least
`corporate_memory_v2.keep_quoted_min_chars` characters (default 20) after
collapsing whitespace, so "yes" or a bare number is withdrawn as before. A kept
row is marked `kept_reason = 'quote_in_conversation'`, with the lost signal's
subject in `kept_subject`, files no retire, revert or recheck, and its proposal
gets one `memory.evidence_kept` audit row with the count and the reason. Later
re-reads of the same conversation end reconcile kept rows as if their lesson
were still stored, even a re-read that follows one which stored no signals at
all: a re-read that finds the lesson again, by subject or statement, re-points
the row and clears the mark, and one that finds neither the lesson nor the
quote withdraws it. This holds for every re-read: a newer prompt version
and an admin's same-end recapture alike. While the switch is on, Loop health
reports `reread_evidence` (`kept`, `withdrawn`) over its window, summed from
those two audit actions. `scripts/restore_kept_quote_evidence.py` restores rows
a re-read withdrew before the switch existed, for the proposals it is given, by
the same rules: dry run by default, `--apply` only with `--expect` naming the
exact evidence ids, restored rows marked like kept ones, one
`memory.evidence_restored` audit row each carrying `--ticket`. It never
restores a row whose proposal still has live evidence from the same
conversation (that row was withdrawn as a superseded duplicate), refuses
`--apply` while an affected item has an open retire or update proposal not
named in `--allow-open-proposals`, checked again inside the restore
transaction after it takes the same locks the withdrawal path takes, in the
same order (proposals, then items), and rolls back when one is open. A second capture at the same version
finds no older signals and changes nothing. If the reconcile fails, the whole
capture rolls back, the older signals stay, and the capture is recorded as
pending, so it is retried like a capture whose signal pass failed (and
abandoned after the same number of attempts, with the older signals still in
place).

**Evidence from an earlier capture of a conversation that kept going.** A
conversation can be captured, then captured again after the person kept
working in it, with a later conversation end. The later capture replaces the
earlier one's signals, so without more, the earlier capture's proposal evidence
stays live with no stored signal behind it (Loop health lists it as unbacked).
The later capture reconciles that evidence by the rules above, for chat and
analyst sessions alike: the earlier capture's signals count as the ones being
replaced, and `signal` evidence of the conversation at any end up to the new
one is considered. One rule differs. A row from an earlier end is re-pointed
only to a new signal with the same normalized statement (of its own kind
first, then of any kind), never by subject alone, because a later turn may
correct a lesson under the same subject. The correction reaches the agent as
a new statement instead of being folded silently into the old evidence. A
re-pointed row moves to the new end. A row whose quote is still in the
conversation is kept, and any other
row is withdrawn, with the same audit rows. Withdrawn evidence is never
restored by a later capture. Unlike the duplicate rule above for a re-read of
the same end, a row from an earlier end whose new wording a withdrawn row of
the same proposal already holds is withdrawn like an unmatched row, and the
withdrawn row stays withdrawn. The evidence table does not record why a row
was withdrawn, so a capture cannot tell a row a person withdrew from one a
capture did. The known gap: that lesson, like one a capture missed with its
quote gone and a later capture finds again word for word, stays without
evidence from that conversation, and the agent, which skips statements already
recorded as evidence, does not propose it again. A lesson whose quote is still in the
conversation is kept rather than withdrawn, so it does not reach this case.

A kept row can still meet a later signal from the same conversation that the
agent attaches to the same proposal as the same lesson under new wording. When
it does, the proposal's live `signal` evidence from that conversation marked
`kept_reason = 'quote_in_conversation'`, at the incoming row's end or earlier,
is withdrawn, with one `memory.evidence_superseded` audit row per conversation
whose `reason` says a later capture backs the proposal. Nothing else is
withdrawn there: no other evidence kind, no row a stored signal still backs,
and no other proposal's evidence. Folding a signal into a proposal's statement
as a caveat (`combine_into`) withdraws nothing, because the combined statement
still holds the kept row's fact.

A capture at the same version and conversation end (the conversation read
again, for example after a facet prompt bump that leaves the signals prompt
version alone) replaces the stored signals without this reconcile, so proposal
evidence can keep wording no stored signal holds. Such a capture of a chat conversation keeps the stored signals instead
(an analyst session can gain turns without its end moving, so it is captured
again as before): nothing is replaced, so the
evidence and the consumed state stay as they are, and personal notes are still
proposed. The admin capture route always replaces them and reconciles.

This starts with the signals prompt version 5 re-read. The 3 → 4 re-read
happened before it and deleted the version-3 signals, and the evidence keeps
only their statement, which version 4 re-extracted, so that transition cannot
be reconciled after the fact. Before an instance moves to
`approval_policy: auto`, an admin should look at open proposals whose live
`signal` evidence no longer matches any stored signal of its conversation.
*Loop health* lists them under *Open memory proposals whose evidence no stored
signal backs* (`unbacked_evidence` on `GET /api/memory/pipeline`), from this
query. Evidence kept because its quote is still in the conversation is left out
and counted on its own as `unbacked_evidence.kept_by_quote`:

```sql
SELECT p.id, p.subject, p.status, p.support_distinct_users
FROM improvement_proposals p
WHERE p.target_kind = 'memory' AND p.status IN ('drafted', 'evaluating', 'unverified', 'verified')
  AND EXISTS (
    SELECT 1 FROM improvement_proposal_evidence e
    WHERE e.proposal_id = p.id AND e.evidence_kind = 'signal' AND e.withdrawn_at IS NULL
      AND e.kept_reason IS NULL
      AND NOT EXISTS (
        SELECT 1 FROM memory_signals s
        WHERE s.source = e.source AND s.thread_id = e.thread_id AND s.signal_kind = e.signal_kind
          AND lower(regexp_replace(trim(s.statement), '\s+', ' ', 'g'))
            = lower(regexp_replace(trim(e.statement), '\s+', ' ', 'g'))
      )
  )
ORDER BY p.created_at;
```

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

Nothing is applied by the agent itself. After each proposal it calls the same
`auto_apply_if_allowed` check the review queue uses, but the policy applies
only `verified` proposals, which the memory checks set. With the default
`review` policy a person decides every proposal.

The agent's policy is the instructions of the seeded `Memory Improvement`
agent profile (slug `memory-improvement`): edit it on `/agents`, or bind the
profile to git. Stored instructions that are still an earlier built-in
default, unedited, are read as the current default; nothing is rewritten, and
edited or git-bound instructions are used as they are. Cost lands in the `llm_calls` ledger under workload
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
writes the same pending note in the person's own scope that the personal line writes
(forced to `pending` in `auto` notebook mode) and no signal. The chat line then
offers **Save for me** and **Suggest for everyone**. Suggest for everyone calls
`PATCH /api/v1/agents/{agent_id}/memories/{memory_id}` with
`{"action": "suggest"}` (`agnes agent memory suggest`), which in one
transaction writes the signal with `confirmed_by_user = true`, `capture_id` =
the note id and the note's own session and turn, and moves the note to the
status `suggested` (`archived_at` set). `suggested` is a code-only value:
`status` has no CHECK constraint, `/settings/memory` shows only `pending`,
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
and its answer is returned as the job's `checks`. It queues a prioritised
`corporate-memory-check` run for those proposals (see
[Memory checks (M4)](#memory-checks-m4)), so a captured fact reaches the queue
`drafted` and becomes `verified` or `unverified` once its checks have run. The
criterion 9 test is `tests/db_pg/test_explicit_capture_end_to_end.py`.

## Kai's approved notes (M5b)

A note a Keboola Kai admin approved is a signal source. It reaches the review
queue as a proposal, like a captured fact, and is never applied without a
review unless the instance opts in (see below).

**Where it runs.** `sync_kai_memory(connection_id)` in
`src/corporate_memory/external_kb.py` is called from the semantic-sources
sweep (`app/api/semantic_sources_refresh.py`) for each enabled Keboola Metastore
semantic source that names a `connection_id` (not legacy credentials), right
after that source's import succeeds. A connection with no such source never
syncs Kai's notes, and a sweep where the import fails skips the Kai read for
that source. There is no separate schedule; the sweep's per-source result carries a `kai_memory` entry with the
counts (`approved`, `created`, `changed`, `unchanged`, `withdrawn`,
`returned`, `restored`, `superseded`, `retire_proposals`, `update_proposals`,
`recheck_items`, `unreadable_ids`, `schema_missing`). A created or changed note
enqueues the same `{"only": "direct"}` improvement job as an explicit capture.

**Read-only.** `connectors/keboola/kai_memory.py` lists the `kai-memory`
objects of the connection's Keboola Metastore with the connection's master
token (`semantic_source_credentials`). Only objects with `status = approved`
count. Nothing is ever written back to Kai.

**One signal per note and connection.** The signal has `origin =
'external_kb'`, `source = 'keboola_kai_memory'`, `source_ref = <connection id>`,
`external_id = <note uuid>` and `thread_id = <connection_id>/<note uuid>`
(migration `0264_memory_external_signals`). The key is per connection: if a
different connection becomes the one that syncs a project, its notes form a new
evidence trail and never overwrite the old one. The sweep imports a project
through one source only (`skipped_duplicate_project`), so one connection reads a
given project per sweep. The signal is marked `approved_upstream`.

**Idempotent.** `upsert_external` stores a SHA-256 of the statement. Reading an
unchanged note again changes nothing. A changed note updates the signal and
makes it drainable again (`consumed_at`, the lease and `attempts` are reset),
so the improvement agent decides it as a new fact. The note text goes through
`prepare_statement`, as a captured fact does, so contact details are masked.

**What the Metastore can answer.**

- `404 Schema not found`: the project has no `kai-memory` type. No notes, and
  `schema_missing` is true. Nothing is failing.
- An empty list: no notes. Nothing is withdrawn. A list that holds objects but
  no approved note is a real answer: the notes it no longer approves are
  withdrawn. So a note deleted while it was the last object in the schema is
  not seen until another object exists.
- Any other error (network, auth, a non-list answer): the connection's entry is
  `error`, and **nothing is withdrawn**. A failed read is never read as "every
  note was deleted".
- An object that does not parse (no id, a missing or mistyped field, blank
  content, content over 4000 characters): skipped, named in `unreadable_ids`
  and logged. The other notes are still synced, and a note already synced
  whose object turns unreadable is never withdrawn on that account.

**Absent, not failing.** With corporate memory off, on the DuckDB backend, or
for a connection that is not a usable Keboola connection (no credentials), the
sync answers `absent` and does nothing. An instance without a Keboola
connection never runs it.

**Domains.** A proposal made from a Kai note takes the memory domain tagged to
its connection (a `resource_source_tags` row of type `memory_domain`) instead
of the model's pick. A connection with no tagged domain leaves the proposal
with no domain, and it waits for a reviewer.

**A note deleted in Kai.** A note the connection no longer lists as approved
(deleted, or no longer `approved`) is withdrawn
(`withdraw_external` sets `withdrawn_at`), and `withdraw_evidence` in
`src/corporate_memory/withdrawal.py` marks the evidence rows of its thread
withdrawn. Withdrawn evidence stops counting as support. For each active item
that evidence reached:

- no revision of the item has any live evidence left: Agnes opens a **retire**
  proposal, with the withdrawal as its evidence. It proposes retirement only
  when the deleted note was the item's only support;
- the item's current revision lost its support but an earlier one still has
  some: Agnes opens an **update** proposal that returns the item to that
  revision;
- the current revision keeps other support, or the earlier revision reads the
  same: nothing is proposed, and the item is listed in the run's
  `recheck_items`. The list is only reported: re-running an item's checks is
  M6's scheduled re-check, which M4's memory checks do not include.

Withdrawal never retires or changes an item by itself. Both proposals go to a
reviewer, are opened once per item, and are asked for checks through
`request_memory_checks` like any other. The sweep skips withdrawal when the
read listed no objects at all.

**A note edited in Kai.** When a live note's text changes, the evidence
recorded for its old text is withdrawn first, by the same rules as a deletion
(`withdraw_evidence(..., changed=True)` withdraws only the rows whose
normalised statement is the old text), and a retire or update proposal it
opens gives the reason that the note "was changed upstream". Only then is the
signal rewritten with the new text and queued again, so the new text is
decided fresh. If the withdrawal fails, the signal still holds the old text and
the next sync retries. A change that only touches whitespace or letter case
withdraws nothing.

**A restored note.** When a withdrawn note is approved again, or a note's
text changes, the signal's `withdrawn_at` is cleared and only the evidence
rows that match its current text are restored (`restore_evidence` with a
statement filter); the machine-opened retire or update proposals that this
note alone triggered for that text and that are still open are rejected with
a note that the Kai note was read again. So a note edited away and back again
gets its first text's evidence back and closes the retire the first edit
opened. Evidence for any other text stays withdrawn: a note that returns with
text no earlier evidence carries restores nothing, and that text is decided
fresh. A proposal that also carries a withdrawal from another note, and a
proposal a person opened, is never touched.

**`trust_upstream_approval`.** `corporate_memory_v2.trust_upstream_approval`
(the `memory_trust_upstream_approval` switch, default `false`, editable in
`/admin/server-config`, read on every call) lets a note that Kai
already approved skip the person: `policy_decision` answers `auto` when the
proposal is an `approved_upstream` create or update, is `verified`, has no
directive findings, names exactly one domain, has no conflict items and has an
audience hint of `org-wide` or none. Neither `approval_policy` nor
`min_distinct_users` is consulted for it. Everything else still waits for a
person. Only `verified` proposals qualify, and only the memory checks set
`verified`: a Kai note's proposal is applied when its checks finish verified,
not when it is written. A Kai note that arrives
while a proposal with the same statement is already open only adds evidence to
that proposal, whether the same-statement attach or the model's own `attach`
decision made it. The payload is unchanged, so the proposal carries no
`approved_upstream` mark and trust never applies to an attached proposal.

## Moving a note between scopes (M13)

One module, `src/corporate_memory/scope_moves.py`, is the only code that moves a
note: `move(note_id, "share" | "unshare", *, reader)` shares an agent's note with
every caller or takes it back. The repository's `rescope` accepts only a
`ScopeMovePermit`, which `scope_moves` issues after its checks, and it repeats
the provenance checks under the note's row lock, so a note made private while it
is being shared stays put. `MemoryItemsPgRepository.add_revision`, the review
path's writer, refuses any item outside the organisation's scopes, so a proposal
can never rescope a note. The refusals:

- `409 memory_not_shareable`: the note is not in one of an agent's two scopes (a
  person's own note never moves);
- `422 repository_derived_note`: `memory_items.source_kind = 'personal_repo'`,
  a note from the person's Personal Knowledge Repository, which stays in the
  person's own scope;
- `422 private_source_note`: `memory_items.private_source_at` is set (its source
  was private when captured, or became private later, through `pin_private`), or
  its repository source cannot be confirmed as not private;
- `422 repository_note_not_shared`: a repository note suggested for
  organisation review whose page's front matter does not say
  `federation_scope: org` right now, or cannot be read.

A repository note reaches organisation review only through `promote`. The
link claim reads the page's labels `FOR SHARE` in the promotion's own
transaction, so a relabel either lands first and refuses it or waits until it
commits; a later relabel pins the note and retracts the undecided promotion.
`suggest_memory_note` refuses every repository note with `422
repository_derived_note`.

`write_memory` applies the same refusals to a new note (`refuse_leaving`), and a
note written with `replaces` keeps the provenance of the note it replaces.
`suggest_memory_note` refuses a pending note the same way, whichever route calls
it. The agent-capture router shares its lessons through `move`, and a capture
`Notebook` passes `source="personal_repo"` through to `write_memory`.
`private_source_at` is set once and never cleared. Nothing marks notes yet: the
Personal Knowledge Repository capture (Scout slice A7) is the first writer, so
until it ships these refusals guard only notes that already carry provenance. A
repository note counts as private for promotion until the repository index can
confirm its label.

### Promotion: suggesting a note for everyone (M13)

Behind the `memory_promotion` switch (`memory.promotion_enabled`, default off),
an active note's owner can suggest it for everyone without giving it up.
`scope_moves.promote(note_id, statement, *, actor_user_id, writes_per_hour, reader)`
checks the note (`memory_not_shareable` for another caller's note,
`memory_not_active`, the provenance refusals above) and hands a permit to
`promotion.submit`, which writes in one transaction:

- an `explicit_capture` signal with `source = 'promotion'`,
  `thread_id = 'promotion:<link id>'`, `capture_id = <link id>`, no `turn_id`,
  the owner as `user_id`, `confirmed_by_user = true` and, for an agent's note,
  the agent's `agent_id`. It holds only the statement the owner submitted
  (whitespace-normalised, contact details masked, at most 600 characters), never
  the note's text, id, revisions or conversation;
- a `memory_item_links` row (`personal_item_id`, `signal_id`, `status =
  'submitted'`), readable only by the notebook's curator. At most one link per
  note is `submitted` (a partial unique index); `promotion_pending` otherwise.

The improvement agent records the signal as evidence kind `promotion` (user,
statement, `agent_id`; no quote and no `signal_kind`, so it counts as
distinct-user support and stays out of the per-kind judgement metric). A
proposal holding live promotion evidence never applies by itself: the policy
answers `review` under `auto`, and `conflict_owner.signal_author` names no
author for a promotion, so the decision owner's path never resolves one
either. A reviewer decides.

**Outcomes.** `promotion.settle_promotions()` runs after every
`review.decide` and at the end of every `run_improvement`, and pages through
submitted links by `(created_at, id)`. `settle_link` decides each one from the
proposals that hold its evidence: an open holder keeps it `submitted`; the
latest applied holder makes it `applied` with `target_kind`, `target_action`
and `target_ref` (the item it created or revised, or the semantic address);
a rejection makes it `not_applied`, except a rejection that only moved the
evidence (`retargeted`, `promoted`); a signal consumed with no proposal, or
given up after three attempts, is `not_applied`. A trigger on
`memory_signals` sets every `submitted` link of a signal `withdrawn` in the
same transaction as any delete or `withdrawn_at` update, so a chat purge, an
account erase or an operator's `DELETE` never leaves a link waiting with
nothing behind it. Erasing the note deletes its links. An account erase
deletes the person's promotion signals and their evidence.

**Withdrawing.** `scope_moves.withdraw(note_id, *, reader)` sets the promotion
signal's `withdrawn_at` and withdraws its evidence rows in one transaction;
the trigger withdraws the link. `promotion_settled` once decided,
`promotion_not_submitted` when nothing waits.

**The draft.** `promotion.draft_statement(note_text, *, note_id)` asks the
memory model for one generalised statement, with the organisation signal
pass's own `DEFAULT_POLICY` after a generalise rule. It returns no statement
(with a reason) when there is no model, the call fails, the statement is empty
or over 600 characters, or it holds a number the note does not; the note's own
text is never offered instead. The call is tagged `workload="corporate_memory"`,
`purpose="personal_promotion_draft"`, so the ops views fold it into `personal_memory` like the other personal passes.

## What is out of scope here

- **M6** — the admin page for review (check results, run detail, loop
  health) and scheduled re-checks of an item's checks.

See [`session-analysis.md`](session-analysis.md) for the signal source the improvement
agent builds memory proposals from.

## Delivery (M3)

With `corporate_memory_v2.enabled` on and the Postgres app-state backend, every
delivery surface reads `memory_items` through one selection
(`src/corporate_memory/delivery.py`). There is no legacy fallback: with it
off, or on the DuckDB backend, nothing is delivered — the bundle is empty,
the per-domain bundles carry no items and `knowledge_search` returns no
memory hits.

**Who receives an item.** Every active item whose scope includes the
caller: its scope is `all` or a group the caller belongs to (matched by
group id, so a renamed group keeps receiving it), and it sits in
at least one memory domain the caller is granted. Admins are granted every
domain but still need group membership for a group scope. An item with no
domain reaches every unrestricted caller in its scope. A scoped agent receives only items in its own domain scope (never a domainless
item), with the groups shared by every person it acts for. There is no vote,
no "required" flag and no `distribution_mode`: approved means delivered, except
to a person who dismissed the item (see *Dismissals and problem reports (M6)*
below).

**Where it arrives.**

| Surface | What it gets |
|---|---|
| `GET /api/memory/bundle`, the chat sandbox rules, the engine workspace | The core set, rendered into `.claude/rules/km_approved.md`; each note names its item id and revision |
| `GET /api/memory/bundle?domain=<slug>` (`agnes pull`) | Every selected item in that domain |
| `GET /api/sync/manifest` → `memory_domains[].md5` | The md5 of exactly the per-domain body above |
| `knowledge_search` | Every selected item, ranked lexically (no embeddings needed) |

**The core set.** Items are ranked by the number of distinct people whose
conversations support them, then by how many conversations retrieved them
through `knowledge_search` in the last 30 days, then by recency, and the core
set is what fits the memory budget, estimated at four characters a token over
each item's title, identity line and statement. Anything that does not fit
stays reachable through `knowledge_search`.

**One memory budget.** A chat session's memory is one selection cut by one
budget (`app/chat/session_memory.py`, `src/corporate_memory/allocation.py`):
the organisation's items, the person's own notes (`agnes_memory.md`) and the
agent's notes (`agent_memory.md`) share `memory.rules_budget_tokens`
(default 15,000), split by `memory.rules_share_organisation`,
`memory.rules_share_personal` and `memory.rules_share_agent` (defaults 0.4,
0.4, 0.2). A share a part leaves unused goes to the parts that still have
items, in proportion to their shares; within a part, notes are taken newest
first. Notes drawn from the person's Personal Knowledge Repository, delivered
only to that person's Private Sessions, take at most
`memory.rules_share_repository` (default 0.5) of the personal share, and room
either half leaves unused goes to the other half first; the laptop copy
(`agnes pull`) never carries them. Every key is read per call and editable in `/admin/server-config`; a
mistyped value is clamped, never trusted. Paths with only organisation items
(`GET /api/memory/bundle`, `agnes pull`, the workspace convergence, memory
check runs) receive the whole budget. The company decisions file keeps its
own budget (`company_decisions.bundle_token_budget`).

**Attribution.** `memory_item_usage` records, per chat conversation, the item
revisions it was delivered (when its rules are materialised for a solo or
agent session, natively or in the engine workspace) and retrieved (when it calls `knowledge_search` from the
sandbox). Analyst sessions on a laptop are not attributed yet.

**Domain views and counts.** `/memory/d/<slug>`, `GET
/api/memory/domains/{slug}` and `GET /api/library/memory_domain/{id}` list the
active items in the domain that reach the caller (an admin sees every active
item), each as `{id, title, content, status, revision, scope, audience}`; `GET
/api/memory/overview` counts the same per domain. The Library's and the
agent builder's domain counts are every active item in the domain. All of
them read `src/corporate_memory/domain_items.py`, which is empty while the
switch is off. There are no votes, tags, categories, confidence,
contributors or follow-ups on an item, and the memory-sourced suggested-action
chips under chat answers were removed with the legacy store; the chat model's
own `next_actions` suggestions stay.

**Not yet.** A web page for reviewing proposals (review is the CLI and REST
surface above), and the analyst corpus's attribution.

### Delivery from Brain pages (`brain_autopilot`)

With the rollout switch `brain_autopilot` on, company knowledge reaches a
conversation through Brain pages instead of the ranked core set. Memory items
stay the store; the switch changes only reach and what is pushed. Turned off,
delivery is exactly as above.

- **Reach without domains.** An item scoped `all` reaches every person whatever
  its memory domains (`admits` in `src/corporate_memory/delivery.py`), in the
  bundle, the chat rules, `knowledge_search`, the received-items list and every
  other reader of `select_items`. Group, user and agent scopes still apply, so
  does the SharePoint guard on an item's sources, and a scoped agent
  (`restricted` audience) keeps its own domain scope. `memory_item_domains` is
  never touched, so turning the switch off restores the old reach.
- **Disputed notes.** An item in an open conflict carries, besides its
  `disputed` mark, one `disputed_notes` line per competing proposal the reader
  may see (its scope admits the reader and its sources pass the SharePoint
  guard): "Disputed: <name> says <statement>. Being decided." The name is the
  verified statement author, else the people behind the proposal's signal
  evidence (at most two), else "another person". The rules render it under the
  item's identity line; `knowledge_search` hits carry it too.
- **Always pushed.** Binding decisions (`km_decisions.md`), personal and agent
  notes as before; in `km_approved.md` the disputed items and, ranked within the
  budget, every company item that no page listed in the index holds at its current revision
  (a new fact before the next page sync, a revised one, or one on the General page,
  whose facts the index never counts as held); and the Brain
  page index `km_brain_pages.md` (`src/brain_pages/delivery.py`): title, page
  id, link and the "In short" lines of every open topic page the caller may
  read (`readable_brain_ids`). It fits the organisation share of the memory
  budget (`memory.rules_budget_tokens` × `memory.rules_share_organisation`,
  6,000 tokens by default) minus the disputed items; when it does not fit, the
  last pages lose their "In short" lines first, then their entries, and the
  file says how many are left out. `GET /api/memory/bundle` returns the same
  index under `pages` (`{pages, unlisted, token_estimate, text, refs}`), which
  `agnes pull` writes to the same file. With no readable page (Brain pages off
  or not written yet) the ranked core set is delivered instead.
- **Pushed for the question.** At a web chat conversation's first user turn,
  `app/chat/brain_page_note.py` matches the question against the readable pages
  (built-in embeddings through `CandidateIndex`, words when no model is
  installed) and prepends the best page in full as an Agnes note, once per
  conversation. Claude Code, Codex and MCP clients get the index and the tool,
  not a pushed page: the CLI hears no question at session start.
- **On demand.** `brain_page` (MCP), `GET /api/brain-pages/read?ref=` and
  `agnes memory page [REF]` return one page by id or title as Markdown, or the
  list of pages. All three answer `404` (the tool is hidden) unless
  `brain_pages` and `brain_autopilot` are on.
- **Use.** The items behind the index's "In short" lines and the disputed items
  are recorded as delivered when a chat session's rules are written; every item
  on the pushed page is recorded as delivered at the first turn; every item on a
  page opened with `brain_page` inside a chat is recorded as retrieved. These are
  the `memory_item_usage` rows the "Was the fact used?" report reads.

## Dismissals and problem reports (M6)

A person sees the items that reach them on `/memory/items` (React, behind
`corporate_memory_v2.enabled`, Postgres-only), linked from the `/memory`
Library page as "Items you receive (N)". Each row shows the item's title,
statement, domains and how many conversations taught it: the distinct
conversations in the evidence of every proposal that wrote one of its
revisions. Withdrawn evidence and evidence with no conversation behind it
(problem reports, Kai notes and notes suggested outside a chat) are not
counted. The list is
`select_items(audience_for(person))`, the same selection every delivery
surface reads.

**Dismissal.** A person can dismiss an item for themselves
(`memory_item_dismissals`, one row per person and item). `audience_for` reads
the dismissals of the people behind the caller into
`DeliveryAudience.dismissed`, and `admits` refuses a dismissed item, so it
leaves the person's chat rules, their `agnes pull` domain bundles (and with
them the manifest md5), `knowledge_search` and the domain views and counts
together. It narrows nobody else's delivery. An agent session
drops an item only when **every** person behind it dismissed it
(`dismissed_by_all`), so one person's preference never narrows another's
answers. An admin's dismissals apply to their own sessions; the admin browse of
a domain still lists every item. Memory-check sessions never carry
dismissals. Restoring removes the row and the item comes back everywhere at
once. Dismissing is not a signal: it says nothing about whether the item is
true, so it never reaches the improvement agent.

**Problem reports.** A person can report a problem with an item they receive.
The note is masked for contact details and recorded as one direct memory
signal: origin `item_report`, kind `user_corrected`, source `memory_item`,
thread id the item id, subject the item's title, statement the note alone, so
an owner who writes the corrected statement can settle a contradiction on the
owner path. The item stays referenced through the thread id: the decision
prompt names it as the item the signal reports, and the run adds it to the
candidates the model sees when retrieval did not find it. Because the note
alone can match a note filed against another item, the same-statement
shortcut looks for a report's match only among open proposals that target the
reported item, and a
fallback proposal written from a report carries the item's statement after the
note. Two people
filing the same note are two pieces of evidence: an item report's evidence key
includes the reporter. The daily cap is counted and enforced in the insert's
transaction, under a per-person advisory lock. A direct improvement run is
queued at once. The model sees the reported item while it is active, so its
decision is an `update`, `retire` or `resolve_conflict` against it, or
`no_change`; the report itself never changes the item. A person
can file at most five reports a day (`429 report_limit`). The audit record
names the item, never the note.

| Surface | Route | CLI |
|---|---|---|
| List what reaches you | `GET /api/memory/received[?include_dismissed=true]` | `agnes memory items list [--include-dismissed]` |
| Dismiss for yourself | `PUT /api/memory/received/{item_id}/dismissal` | `agnes memory items dismiss <id>` |
| Restore | `DELETE /api/memory/received/{item_id}/dismissal` (`204`) | `agnes memory items restore <id>` |
| Report a problem | `POST /api/memory/received/{item_id}/reports` `{"note"}` (`202`) | `agnes memory items report <id> --note …` |

Every route is any signed-in person's, about their own delivery only; an item
that does not reach the caller is `404 item_not_found`, and an agent token is refused. None of them has an MCP tool: dismissing and reporting
are a person's own judgement about what they receive.

## Memory checks (M4)

A memory check proves a proposed change makes an agent's answer better before
anyone relies on it. It is a question plus the claim a correct answer states
and the phrases only a wrong answer contains, run against an agent twice over: once without the proposed
change and once with it applied as a candidate overlay (the same memory bundle
with the change in it, as it would be after approval). Only check runs
receive the overlay; no real session ever does.

### What a check holds

A check has a question and an expectation block with these keys:

| Key | Matched how |
|---|---|
| `must_state` | One sentence, the claim a correct answer states. A model judge reads the question, the claim and the answer and decides whether the answer states the claim in substance, in any wording; an answer that leaves out the claim's key value, contradicts it, offers it as one possibility among others or says it does not know fails. A judge call that keeps failing makes the attempt an error, never a pass or a fail. |
| `must_contain` | When the check has no `must_state`, its phrases, joined, are the claim the judge reads, so an answer passes when it says the same thing in other words ("don't name them" for "anonymous"). Next to a `must_state` they decide nothing. Either way, whether each phrase appears word for word (case-insensitive over NFKC-normalised text with whitespace collapsed) is recorded on the attempt as a literal match, never as the verdict. |
| `must_not_contain` | A phrase only a wrong answer would assert. When it appears word for word, the judge decides whether the answer asserts it; only then does it fail the attempt, so "not when it is sold" passes a check that forbids "when it is sold". A phrase that does not appear costs no judge call and fails nothing. |
| `tables` | Each table id must be touched by one of the run's tool calls (as a whole word in the call's arguments). The check job drafts only tables the check runner's account can read; a table outside its reach could never be touched, so the check would fail with and without the change. |
| `metrics` | Each metric id must be looked up through a metric or semantic tool call or a shell call naming it. |
| `expected_source` | One mapping naming the item (`{"memory_item": "<id>"}`) or the semantic annotation (`{"annotation": "<address>"}`) the answer should rest on. It is recorded as grounding on every attempt and never decides the verdict. |

At least one of `must_state`, `must_contain` and `must_not_contain` is
required; `must_state` is at most 300 characters, and each phrase list holds at
most five phrases of at most 120 characters. An attempt passes when every
expectation in the block holds.

The check job drafts `must_state` and up to two `must_not_contain` phrases,
never `must_contain`: literal phrases fail correct answers worded differently
("1 February" against "February 1st"), so a good change showed no lift. A
drafted `must_not_contain` phrase that the claim itself contains is dropped,
because a correct answer would contain it too ("when it is sold" inside "not
when it is sold"). When a new evaluation of a proposal starts and every check
the job drafted for it carries no `must_state` (it was drafted before the
judge existed), new ones are drafted and replace them, so re-queuing an older
proposal tests it with a judged claim; a redraft that yields no check keeps the
old ones. An item's adopted checks and
checks a person wrote keep their `must_contain` phrases, which the judge now
reads as the claim; a literal match alone never decides an attempt.

Each attempt records the answer it graded (contact details redacted, at most
4,000 characters) and its literal matches. The Checks panel on a proposal and
an item shows, for each check, the question, what a right answer says, what a
wrong answer says, a one-sentence verdict, and the latest answers with and
without the change; an arm whose attempts all failed says what failed (the
assistant timed out, the chat engine failed, the budget ran out) instead of a
count of zero. When the proposal's latest evaluation did not finish (still
running, stopped by a decision, or `unverified` for any reason other than
`no_lift` or `regression`), the verdict says so and why, the same reason the
summary gives, and never says whether the change helps; answers from that
evaluation are marked partial, and answers from an earlier evaluation say so.

### The lifecycle

A proposal moves `drafted → evaluating → verified | unverified`. The check job
drafts one or two checks for it (and finds up to two nearest items' checks to
run as regression checks), runs each check `check_runs_per_arm` times without
the change and the same number with it, then scores the result. It is
`verified` when the candidate pass rate beats the baseline by at least
`check_margin` and no proposal check and no regression check does worse with
the change. Otherwise it is `unverified`, with a reason: `no_checks`,
`incomplete`, `error` (an attempt kept failing, or the model provider refused
the drafting request outright; the worker log names the provider's reason),
`regression`, `no_lift`, `checks_redrafted` and `unproven` (both arms failed
every answer; see `approval_policy`), `budget_exhausted`, `stale`
(the evaluation's run stopped making progress: its lease expired and nothing
renewed it for 2 hours), `audience_not_checkable`, `domains_deleted` or `directive_flagged` (the
proposal carries directive findings, so its text is not run as an agent turn;
it ends before anything is drafted or spent). An evaluation whose proposal was
decided while it ran is `abandoned` with reason `decided`, and the proposal
keeps the decision a person made.

A correction (`update` or `resolve_conflict`) also runs up to two of its
target item's own checks, and those checks assert the fact the correction
replaces. So the drafting model sees them too, and for each one whose correct
answer the correction changes, it writes a revised check: the same question,
with the claim a correct answer states after the correction. The revised check
runs as one of the proposal's own checks, and the original is left out of the
regression set. A target check the model leaves unrevised still runs as a
regression check, so a correction that drops or breaks a different claim on
the same item is still caught. Checks of other items always run as regression
checks.

A proposal or applied item addressed to a group is checked as that group's
members see it: the check session reads what that group's members receive (items for
everyone plus that group's, never another group's or anyone's personal
notes). A group that was deleted or has no active members is never checked as
everyone: the evaluation ends `audience_group_unavailable`, the proposal gets
`needs_person: group_unavailable`, and a re-check of an applied item records
the same reason, never a failing verdict and never a proposal; the Knowledge
item list returns `check_blocked: group_unavailable` for it. Each tick re-queues
such a proposal once its group has an active member again, within the daily
check budget and the usual three proposals per tick. An item applied without
checks has no checks to re-run, so nothing drafts checks for it. A proposal in any memory domain is checked, including
a domain shared only with a staff group: a check session sees the memory
domains the runner reaches (granted to the `Everyone` group or with the
everyone scope) plus the proposal's own domains, the same in both arms. That is
what the item's real readers receive. The extra domains belong to that one
check session, never to the runner: its grants and group memberships do not
change, and its own sandbox, knowledge search and bundle outside a check
session still see only what everyone sees. A proposal that names several
domains is checked against all of them at once, a library larger than any one
reader's. That errs toward `no_lift`, which leaves the proposal to a person,
never toward a false `verified`. It also runs the regression checks of every
domain the item would join. A proposal whose every named domain
has been deleted, and is not shared with everyone, ends
`domains_deleted`: no reader would receive it.

An `audience_not_checkable` verdict is looked at again on every tick. When
the proposal addressed to everyone can now be checked, for example because it
was judged before checks reached every memory domain, the tick re-queues it,
at most three per tick and only while it has fewer than two evaluations. A
proposal addressed to a group that is not checkable stays `unverified` for a
person until the next tick re-queues it.

### Settings

Four keys under `corporate_memory_v2`, read on every call:

- `check_daily_budget_usd` (default `5.0`, `0` to `1000`) — the day's spend cap, UTC.
  `0` turns checks off, and every proposal then waits for a person.
- `check_runs_per_arm` (default `3`, `1` to `10`) — attempts per arm.
- `check_margin` (default `0.5`, `0.1` to `1.0`) — the pass-rate lift a proposal must show.
- `check_parallel_attempts` (default `4`, `1` to `16`) — how many attempts of one
  proposal's evaluation run at the same time, each in its own chat session. `1`
  runs them one after another.
- Early stop — an evaluation ends as soon as the proposal can no longer be verified. After every
  attempt the runner takes the best lift the unfinished runs could still produce
  (every open run of the candidate arm passes, every open run of the baseline arm
  fails) and stops when even that is below `check_margin`. That covers a proposal
  whose runs all fail with it, and one whose runs already pass without it. The
  rest of that evaluation, including the neighbouring-item runs, is not paid for;
  runs that never started are closed without a verdict. The proposal ends
  `unverified`. When every proposal-check run of both arms reached its required
  attempts, the reason and rates are exactly what the full evaluation would give
  for the proposal's own checks (`no_lift`, or `regression` when the candidate was
  worse on one); otherwise the reason is `no_lift` and an arm's rate is shown only
  if all its proposal checks finished, so a rate can be missing. An arm has
  finished when each of its proposal-check runs reached its required attempts,
  the same rule the full scoring uses. A stopped check reads `regression` only
  when the attempts that did not run could not undo it: for some check, the
  runs with the change, even if every remaining one passed, stay below the runs
  without it, even if every remaining one failed. Otherwise it reads `no_lift`.
  With both rates present `memory_settle_unproven` treats it like any finished
  evaluation: 0 and 0 is redrafted once, then `unproven` (a redrafted
  evaluation that stops early again takes the same path). In every case
  `memory_settle_unproven` acts only on what the finished attempts prove, never
  on a guess about the runs that did not happen:
  - every attempt without the change ran and was right, and no run with it has
    failed: the create is already known whatever the rest would have shown, so
    it is closed as already known (with the candidate rate empty when the runs
    with it did not finish);
  - every attempt without the change ran and was right, and a run with it
    already failed: the full evaluation could only end `regression`, so the
    reason is `regression` and the proposal waits for a person;
  - the runs without the change were right so far but some did not run: a
    remaining one could fail, so nothing is proven, both rates are left empty
    and the proposal waits for a person;
  - anything else waits for a person. In
    particular 0 and 0 is never assumed while a run of either arm is short of
    its required attempts, since an open attempt could still pass.
  Every run of an evaluation that stopped early carries `stopped_early` in its
  `detail`; the review API's `verification.stopped_early` reports it and the
  proposal page shows **Stopped early** with which arms finished. Nothing extra
  runs to settle a proposal. Attempts already running finish and are counted.
- Fair scoring — three changes that keep a
  check's verdict meaningful.
  - **Checks that may give their answer away are flagged.** The drafting prompt adds a rule: never word a
    question so that it contains the claim `must_state` states. A stored check whose question holds at least
    80% of the content words of its `must_state` (case-folded, filler words dropped, a trailing plural `s`
    ignored) is flagged: the review API's `may_give_away_answer` is true and the proposal and item pages say
    *This check's question may give away its answer*. The flag never drops a check, never re-drafts it and
    never changes a verdict: a question that names both options can still measure something, and a fair
    question that restates its subject can score as high as one that gives its answer away.
  - **A neighbouring item's check fails a proposal only when it is reliable and dropped by the margin.**
    The proposal's own checks keep "any drop fails" and the revised-check rule. A `regression`-role check is
    reliable when its latest closed run with its own item (the candidate arm of its own proposal's
    evaluation, or a re-check) before this evaluation started was a clean pass. A check that is not reliable
    is left out of the verdict, its item is re-checked through the usual re-check request, and the review
    API lists it in `verification.unstable_checks` (*Not counted* on the proposal page). The left-out check's
    runs in that evaluation carry `skipped_unreliable` in their `detail`, so nothing is recomputed later. A
    proposal verified with a neighbour left out is not applied automatically until that check's re-check,
    run after the evaluation, has settled: a clean pass lets the policy apply it on the next tick; a re-check
    that is flaky or failing leaves it waiting for a person (`verification.neighbour_hold` is
    `recheck_pending`, then `unreliable`). When no re-check has closed 3 days after the evaluation finished
    (the daily budget, a deduplicated request), the hold passes to a person (`recheck_missing`, "the
    neighbouring check's re-check has not run"). A neighbour whose item is no longer active holds nothing.
    Loop health's `review_work.stuck_on_neighbour_recheck` counts the
    verified proposals in `recheck_pending` that the approval policy would otherwise apply automatically
    (one that needs a person anyway stays in `waiting_on_person`), aged from when their checks finished. A reliable check counts only when
    its worst possible rate without the change minus its best possible rate with it, counting the attempts
    that never ran as passes on the candidate arm and failures on the baseline arm, is at least
    `check_margin`. With complete runs that is a plain drop of at least the margin: at 3 runs and a margin
    of 0.5, 3 of 3 → 2 of 3 no longer fails a proposal, 3 of 3 → 1 of 3 does. The review API's
    `verification.worse_checks` lists the checks by the same rule, `verification.neighbour_margin` carries
    the bar, and `evaluation.worse_from` (`own` or `neighbour`) tells the queue which kind failed it. Every
    run an evaluation closes under these rules carries `fair_scored` in its `detail`; an evaluation without
    it, scored before fair scoring existed, keeps its old list.
  - **A waiting proposal whose only evidence was withdrawn is held.** From the moment its last live support
    evidence is withdrawn, its **Why** reads *Its only evidence was withdrawn*, the API returns
    `evidence_withdrawn_at`, and automatic approval never applies it. Under `approval_policy: auto` the
    check tick rejects it once it has had no live evidence for 7 days, with no reviewer named
    (`policy_decision` `auto`), a system note and a `memory.proposal_decide` audit row with reason
    `evidence_withdrawn`. New evidence before then lifts the hold. Under `review` it waits for a person.
  - Stored verdicts are not re-scored; only evaluations that finish later use these rules.

### Cost

Drafting and attempts record their calls in the `llm_calls` ledger under the
workload `corporate_memory` with purpose `memory_check_draft`,
`memory_check_grade` (the judge) or `memory_check_run`. The judge runs on the
corporate-memory model (`corporate_memory_v2.model`), once per attempt of a
check with a `must_state` or `must_contain`, and once more for each
`must_not_contain` phrase that appears word for word in the answer; its calls are booked to the attempt's session,
so an attempt's and an evaluation's cost include them. The broker writes
ledger rows in batches (up to 30 seconds late), so the cost an attempt stores
when it finishes can be short; every check tick re-reads the ledger for
what finished between 90 seconds and 7 days ago. An attempt stores its
session's ledger total, a run of a finished evaluation the sum of its
attempts, and a finished evaluation the sum of its attempts plus the drafting
rows booked to its proposal between its start and its finish. A tick that
finds nothing changed writes nothing. The judge reads the
whole answer; an answer over 60,000 characters is not judged and makes the
attempt an error. The day's budget counts those rows and also any `llm_calls`
row whose session is a check attempt's session, so a missing label can only
over-count, never under-count. The check budget is the only spend cap on the
runner: the chat per-sender cap (`chat.daily_anthropic_spend_usd`) is for
people and does not apply to `memory-check-runner@system.local`, so a person's
cap never stops a check and the check budget alone decides how much checks
spend.

The check budget is checked before each attempt starts. An attempt that starts
holds back one attempt's estimate until it finishes and for 90 seconds after,
until its cost is in the ledger, so parallel attempts never pass the budget
together. When only those held-back estimates stand in the way, the next
attempt waits for them to clear and the evaluation goes on; an attempt that
failed in the engine and spent nothing never makes the budget look spent.
Attempts already running when the budget is spent finish and are counted.

When the day's recorded spend leaves no room for another attempt, the job
claims no new proposals; they stay `drafted` for the next day. The evaluation
running then is scored from the attempts it finished when every arm already
has the completed attempts a result needs (two of three); otherwise it ends
`unverified` with `budget_exhausted`, and its runs still record the answers it
paid for, so the proposal's check summary shows them. Either way the run stops
there rather than moving on to the next proposal.

Before an evaluation's first attempt, and again each time it resumes, its open
attempts are priced at the mean cost of a check attempt over the last 7 days
(`$0.50` with no history). When that total would fit a whole day's budget but
not what is left of today's, no attempt starts. The evaluation stays open, the
proposal stays `evaluating`, and the evaluation is parked until the reset at
00:00 UTC (its lease is held by `budget_wait` until then). The tick moves on:
smaller proposals that fit today's budget are still claimed and checked, and
the stale sweep leaves a parked evaluation alone. A parked evaluation reads
`budget_wait` as its reason in the API, and its check wait gives the reset time
and its place, ahead of the queued proposals because it resumes first. A budget
raised during the day reaches it only after the reset. An evaluation larger
than a whole day's budget is not held back; it runs until the budget stops it.

### The runner

Checks run as `memory-check-runner@system.local`, a system identity with the
access every person has and never Admin: it reaches everyone-scoped grants,
and every check or re-check tick puts it back in the seeded `Everyone` group,
so whatever an admin shares with `Everyone` (a memory domain, a data package)
reaches the checks too. A question that
needs a restricted table therefore fails in both arms and leaves the proposal
to a person. The runner's sessions never appear in session analysis, memory
signals, usage (`memory_item_usage`) or anyone's history, and a check
runner's sandbox is closed after every attempt.

The runner may hold `check_parallel_attempts` chat sessions at once. For this
identity only, the per-user chat cap (`chat.concurrency_per_user`) is raised to
`check_parallel_attempts` when that is higher; every other user keeps
`chat.concurrency_per_user`.

An evaluation's attempts run in parallel on the chat loop, on up to
`check_parallel_attempts` threads, each driving one attempt position at a
time. Each position runs at most one live attempt (a unique index
on the run and ordinal), and the lease is renewed before every attempt. When
one position has to stop the evaluation (its lease was taken, the proposal was
decided, the budget ran out, or the tick's time ran out), no new attempt starts
anywhere; the attempts already running finish and are recorded, and only then
is the evaluation paused or closed, once.

A failed attempt (the engine turn failed or timed out, or its rules were not
materialised) is retried in a fresh session; a position that errors twice is
lost. Lost positions do not stop the others while the evaluation can still be
scored: a proposal is scored from the attempts that completed when each check's
arm completed at least two thirds of its `check_runs_per_arm` runs, rounded up
(all of one or two, two of three, three of four). Once an arm has lost more
positions than that allows, the evaluation stops and ends `unverified` with
reason `error`. A proposal whose first evaluation ended `error` is checked
again on the next tick; after a second it waits in Review, never applied. An
attempt's error names its cause: `turn_failed` (with the engine's error kind
when it reported one, as in `turn_failed:engine_error`), `timeout`,
`concurrency_cap`, or `chat_limit` when a sending limit refused the turn (the
message length, the conversation's token budget or the sender's rate), never
`budget_exhausted`, which only the check budget sets.

An attempt refused a sandbox because the host is full (`sandbox_full`: the
docker provider's `chat.docker_max_total_sandboxes` is reached and no paused
sandbox can be freed) is not an error. Its position waits 15 seconds and tries
again, until the tick's time or the budget runs out. The refusal is recorded on
the attempt, but it does not count toward the two errors that lose a position,
it does not hold back budget, and the review page does not list it as a failed
attempt. A turn refused before its chat session exists because the runner
user is at its concurrent-session cap (`concurrency_cap`) waits the same way:
no attempt is recorded, nothing is spent, and the worker log names the runner
user, the check, the arm and the position at warning level. A cap or host that
never frees therefore pauses the evaluation at the end of every tick rather
than ending it as `error`; the warning log is the signal.
With `check_parallel_attempts` above the host's sandbox limit, the
extra attempts therefore queue rather than fail. When concurrent spawns find
the host full, they free paused sandboxes one at a time, so each frees a
different one. A
proposal has one to four checks (up to two drafted and up to two regression
checks), so with `check_runs_per_arm: 3` its evaluation is 6 to 24 attempts;
an explicit capture's proposal then finishes in a few rounds of parallel
attempts rather than one attempt at a time, which is what spec §10
criterion 9's five-minute target needs.

### The job and re-queues

`corporate-memory-check` runs every 10 minutes on processes that run chat
(`all` and the gateway role), on the agent lane, one run at a time: a run that
starts while another holds the instance-wide lock ends at once with
`another check run is in progress`. A run first resumes any evaluation left
running and claims new proposals only when there is none. `POST /api/jobs` accepts it on role-split
processes too; the job then waits until a chat-capable process claims it.
M5's `request_memory_checks` (explicit capture and Kai-note withdrawal) queues
a prioritised run for named proposals ahead of that batch.

Re-queues are bounded so a proposal is not re-run on the same evidence: a
`budget_exhausted` proposal is re-queued only while budget is left; `error`,
`stale` and `no_checks` at most twice; `checks_redrafted` once, with new
checks (see `approval_policy`); `audience_not_checkable` only once it can be
checked (see above); `no_lift`, `unproven`, `regression`, `domains_deleted`,
`directive_flagged` and `verified` never. A person can always re-queue
with `POST /api/memory/proposals/{id}/evaluations` or
`agnes admin memory checks run --proposal ID`.

### Applying and adopting

Under `auto`, a `verified` `create` or `update` proposal that meets the policy
is applied without a person. Applying a proposal, by anyone, makes its checks
the item's checks; an `update` or `resolve_conflict` supersedes the item's
old checks only when it brings checks of its own, which it always does when it
revised one of them. When its latest evaluation is `verified` and the statement
was not edited at approval, the target's checks that evaluation ran as
regression checks stay active: they held with the correction applied. Re-running an item's checks against later revisions
is M6's scheduled re-check.

### REST and CLI

| Method | Path | What |
|---|---|---|
| `GET` | `/api/memory/checks` | List checks, filtered by `proposal_id`, `item_id` and `status` |
| `GET` | `/api/memory/checks/{check_id}` | One check with its latest runs |
| `POST` | `/api/memory/proposals/{proposal_id}/evaluations` | Re-queue the proposal's evaluation |
| `PUT` | `/api/memory/proposals/{proposal_id}/statement` | Rewrite a waiting proposal's statement; its drafted checks are retired and run again on the new text |

Proposal detail carries a `verification` block. The CLI is
`agnes admin memory checks list|show|run`. The read audit action is
`memory_check.browse` and the mutation is `memory_check.evaluation_requested`.
The routes are admin and curator routes under the same rules as the review
queue.

### Reading an instance's queue from outside

`scripts/memory_proposal_probe.py` answers "why does every proposal say
Checks inconclusive" from a laptop, with an admin's saved `agnes` CLI token and
GET requests only. For each memory proposal it prints the signal kinds and
statements behind it, its audience hint, its latest evaluation with the
reason, and the checks and runs drafted for it. It then prints the
`corporate_memory_v2`, `session_analysis`, `ai` and `chat` settings, the
serving process's roles and lanes, the totals of the check and improvement
jobs' results, and the model calls their recent working runs made, by purpose,
model, status and error type.

```bash
AGNES_PROFILE=<profile> python scripts/memory_proposal_probe.py --server https://<your-host> --redact --json probe.json
```

`--redact` replaces titles, statements and questions with their length, and
the phrases a check run matched or missed with their count, for a report that
leaves the instance. `--dsn` adds the improvement agent's decision reason from
Postgres, over a read-only connection. The server must be `https` (plain
`http` only for localhost), a status with 200 proposals or more is reported as
truncated, and the script exits non-zero when any request failed, so an expired
token never reads as an empty queue.

### Promoting a check into the company-brain benchmark

`src/corporate_memory/check_expect.py::to_benchmark_expect` turns a check's
expectation into a benchmark `expect` block: the keys carry over, including
`must_state`, which the benchmark's judge reads as the expected claim beside the
lesson's statement, and a `{"memory_item": ...}` source is renamed to the benchmark's `memory_item_for`
key, taking a lesson id when the benchmark names the lesson by another id than
the instance's item.

## The improvement page (M6)

`/admin/improvement` is where reviewers work the Improvement Loop. It needs
`corporate_memory_v2.enabled` and the Postgres app-state backend; otherwise
every route redirects home. Each tab is its own React route sharing one tab
strip (nav label "Improvement", under Library in the admin sidebar):

| Tab | Path | Who | What |
|---|---|---|---|
| Review | `/admin/improvement` | admins and memory curators | Proposals by view (Waiting, Applied, Rejected) with action, support, check result, a narrower suggested audience and directive findings. Admins also see semantic-layer proposals. |
| Proposal | `/admin/improvement/proposals/{id}` | the same | Statement first (beside the current item's for an update), evidence, checks and their runs, and for a semantic proposal its edit; Why, Created and who decides sit in Details. A contradiction with an open `memory_conflict` decision request (`conflict_request` on the detail) leads with the decide page's choice of the two versions and settles through `POST /api/decision-requests/{id}/decision`; a settled one says who settled it. Approve asks only for an optional note (Change who it reaches opens the scope and domains); Edit statement rewrites a waiting memory proposal and runs its checks again; Reject, Re-run checks and (admins, semantic proposals) Move to memory are in the menu. |
| Corporate memory (items) | `/admin/improvement/items` and `/items/{id}` | the same | Active and retired items; an item shows its revisions, the evidence of the proposals behind them, its checks and the chat conversations that were delivered or retrieved it, with session analysis's outcome for each. Retire is in the menu. |
| Conflicts | `/admin/improvement/conflicts` | the same | `resolve_conflict` proposals, open and settled, naming the items involved. |
| Source gaps | `/admin/improvement/source-gaps` | admins | Open semantic-layer proposals and the annotations already written. |
| Open questions | `/admin/improvement/questions` | admins | Open knowledge questions, answered or dismissed here. |
| Loop health | `/admin/improvement/health` | admins | Whether each job of the loop runs, what memory costs, the signals arriving and how reviewers judged each kind; see *Loop health and Impact* below. |
| Impact | `/admin/improvement/impact` | admins | Spec §10 criterion 7: proposals created and approved, the share verified, items delivered, and conversations an item reached beside ones none reached, per Conversation Theme, Category and Topic. |

The strip is five tabs (TEAG-956):
Review, Corporate memory, Open questions, Source gaps and Health & impact.
Conflicts is Review filtered on the Resolve conflict action, with an Items
involved column from the proposal's `conflict_items`; Health & impact is
`/admin/improvement/health` with Loop health under "Is it running" and Impact
under "Is it helping", one window for both (14 days by default).
`/admin/improvement/conflicts` and `/admin/improvement/impact` redirect there.

Who reaches the page is the `memory_reviewer` check: an admin, or anyone
holding a `memory_domain_curation` grant on at least one domain. Curators who
are not admins have no admin sidebar; the `/memory` Library page shows them a
"Review proposals" link on its memory band. The API applies the same rules as
the review queue above; the page never widens them.

### Moving a semantic proposal to memory

An admin can move an open semantic-layer proposal to memory
(`POST /api/memory/proposals/{id}/retargeting`, `agnes admin memory
proposals retarget <id> --to memory [--statement …] [--domain …]`). The
semantic proposal closes as rejected with `policy_decision` `retargeted`, and
a memory `create` proposal opens with every live evidence row copied and
`retargeted_from` naming the original. Only this direction is built: moving a
memory proposal into the semantic layer needs an address and a data probe,
which is the semantic layer's own machinery. The new proposal stays
admin-only (a curator neither lists, reads nor decides it), because its
evidence may quote conversations about data a domain's curators cannot read.
Once approved, the item is an ordinary item; the evidence stays on the
proposal, and an item's evidence list leaves it out for curators.

### Open knowledge questions

An open knowledge question gathers the `knowledge_missing` memory signals
whose subject is the same once case and spacing are ignored. Its history
carries across signals prompt versions: each conversation counts with the
signals of the newest prompt version that captured it (the highest complete
`memory_signal_captures` version), so a prompt bump neither resets a question
nor counts a re-read conversation twice, and a re-read that no longer finds
the question drops that conversation from it. Each question reports its
signals per prompt version (`versions`). Signals are read by kind, never by the improvement
agent's consumption watermark, so a conversation the agent already processed
still counts. A question has no state until it is decided:

- **Answer** records the answer as a direct memory signal (origin and source
  `open_question`, kind `user_taught`, confirmed, contact details masked) and
  queues a direct improvement run. The answer reaches Review as an
  improvement proposal like any taught fact; nothing is written to memory
  until a reviewer approves it.
- **Dismiss** takes an optional note. A question answered by a company
  decision cannot be dismissed.
- **Request a decision** files a decision request from the question
  (`POST /api/decision-requests` with `open_question_id`, behind the
  `company_decisions` switch). The request goes to the decision owners of its
  domain. When it is decided, the question is marked `decided` with the
  `decision_id`, and no memory signal is written: the decision reaches agents
  through `km_decisions.md` and the `decision` result of `knowledge_search`.
  See [Company decisions](../app/user_docs/company-decisions.md).
- **Reopen** clears the decision.

A decision stores the conversations it considered. The question is open again
(`reopened`) as soon as a conversation outside that set asks it in a signal
recorded after the decision; re-analysing a conversation the decision already
saw does not reopen it, even though its signals are rewritten, and older
history that joins a question on a prompt bump does not either.

Questions are not merged by meaning, but they are related through
Conversation Topics (`session_conversation_paths`). Each question lists the
Conversation Topics its conversations fall in, with the number of
conversations in each (`topics`, most first), so a question that keeps coming
back in one Topic shows it. Two questions are **paraphrases** when their
conversations share a dominant Conversation Topic and their subjects overlap
on content words (`lexical_score` of at least 0.5); paraphrases form groups,
and each question lists the others (`paraphrases`). Each question keeps its
own key and decision: the group is for reading, never a rewrite. With no
taxonomy yet, `topics` and `paraphrases` are empty.

Routes (admin only, person credential, Postgres-only):
`GET /api/memory/open-questions`, `GET /api/memory/open-questions/{id}` (one
question with its 200 most recent conversations and its paraphrase group's
counts), `POST /api/memory/open-questions/{id}/answer`,
`PUT /api/memory/open-questions/{id}/dismissal` and `DELETE` on the same path.
CLI: `agnes admin memory questions list [--all] | show <id> | answer <id> --answer "…" |
dismiss <id> [--note …] | reopen <id>`. Audit actions:
`memory.open_question_answered`, `memory.open_question_dismissed`,
`memory.open_question_reopened`; the list and the single question are
audited as `memory.signals_browse`.

#### Decided in place (`memory_question_decide`)

Behind the rollout switch `memory_question_decide` (off by default, needs
`corporate_memory_v2`; Postgres-only), an admin decides an open question from
its panel and the people who asked are told. Code:
`src/corporate_memory/question_decide.py` and
`src/corporate_memory/improvements.py`.

- **Who asked.** `askers(question, viewer_id)` names an asker only when every
  signal of theirs in the group reaches the viewer under
  `question_asks.signal_reach` (a `personal` signal never does; a `team` one
  only a member of the asker's groups, or the listed knowledge group); the rest
  are counted in `others`. Each named asker carries times asked and first and
  last asked, from `OpenQuestion.asks`.
- **Draft.** `draft_answer` makes one `extract_json` call through
  `build_memory_extractor` (`llm_context` workload `corporate_memory`, purpose
  `open_question_draft`) on the group's wordings, topic names, domain and
  counts, never conversation text, with `user_id` set to the caller so the
  `llm_calls` ledger prices it per person under purpose `open_question_draft`.
  The route allows 20 drafts per person an hour through the shared limiter
  (`429 rate_limited`). It returns the answer, a destination (`decision`,
  `metric`, `memory`) and a reason; the admin picks.
- **Resolution.** `resolve` takes `memory` (the existing answer path),
  `decision` (only while the company decision log is on,
  `409 decisions_unavailable` otherwise; `prepare_record` in the caller's name, in the group's domain,
  source ref `open_question`; `company_decisions_repo().insert(row, then=…)`
  closes the group as `decided` with the decision id in the same transaction,
  under the question's advisory lock) or `metric` (`annotation_review.submit_finding`
  `append_caveat` on `<address>/ai_context`, and the group closes as
  `answered` with the proposal id in its note).
- **When askers hear.** A decision or a metric note announces at once. A
  memory answer announces only when its proposal is applied:
  `review.decide` calls `announce_applied_answer` after an approval (by a
  reviewer or by policy), which finds evidence with source `open_question`,
  takes the answered group by its id and tells its askers, leaving out the
  approver and the person who wrote the answer. It announces only when the
  evidence carries the group's current answer (its statement matches the
  current answer signal's, `memory_signals_pg.statement_of`), which holds for
  a policy approval inside the improvement run and for a proposal the answer
  was merged into, while an older answer's proposal never speaks for a newer
  answer; the notice key carries the proposal id.
  Only an item scoped `all` is announced, and only to askers its domains reach
  and its SharePoint sources allow (`delivery.sharepoint_readable`). A rejection announces
  nothing. One person gets one notice per question: the requester and voters
  of a decision request get `decision_request_resolved` and never
  `open_question_resolved` for the same decision.
- **Announcement.** `announce` publishes `open_question_resolved` to each
  asker except the person who decided, titled with the wording that asker last used, when
  the group's domain is in their memory audience and, for a decision, when
  `can_see_row` lets them open it. `request_links.announce_to_askers` runs
  after `request_notify.resolved` wherever a decision request with a question
  key is decided (a decision recorded or linked in `decide_request`, or one
  confirmed later through `announce_answered`), leaving out the requester and
  voters that `request_notify.resolved` already told.
- **Improvement Summary.** `improvements(since, until)` lists decisions confirmed
  in the period (`company_decisions_pg.confirmed_between`), applied
  `memory`/`semantic_model` proposals whose scope is `all` and not admin-only
  (`improvement_proposals_pg.applied_between`), and groups answered or decided
  in it; a group whose wording trips `question_screen.blocked_by` is counted in
  `questions_not_listed`. `to_markdown` renders the release-notes text.

Routes (admin only, person credential and transcript access, like the rest of
open questions; `404 not_found` while off): `POST /api/memory/open-questions/{id}/draft`,
`POST /api/memory/open-questions/{id}/resolution`, `GET /api/memory/improvements`;
`GET /api/memory/open-questions/{id}` adds `askers`. CLI: `agnes admin memory
questions draft|decide`, `agnes admin memory improvements`. Audit actions:
`memory.open_question_draft`, `memory.open_question_resolved`,
`memory.improvements_read`.

#### Offered in chat (`memory_question_offers`)

Behind the rollout switch `memory_question_offers` (off by default, needs
`corporate_memory_v2` and agent profiles, since the person's off switch
lives on Settings → Memory; Postgres-only, no LLM calls), an open question is
offered to a person who may know the answer, in their own web chat, as a line
under a finished answer: "Colleagues have asked: *question* Do you know?" with
**Answer** and **Not me**. The server picks the question and renders the line;
the question text never enters the assistant's context, because it was
written from another person's conversation.

- **When.** After a turn of the person's own web conversation ends with an
  answer (`POST /api/chat/{chat_id}/question-offer` with the turn id, called by
  the web chat). Never in a conversation that is shared, in a channel, private
  (`private_since`), started without memory, delegated, an agent thread, an
  authoring profile, or created by an agent run, the API or a schedule; only
  `effective_origin == "session"` on the web surface. The turn must be the
  conversation's latest and end with an assistant message.
- **Which question.** `src/corporate_memory/question_asks.py::eligible_for`
  (`questions=` takes a precomputed `open_groups()` list). A question must pass
  `question_is_offerable`: it is open, at least one wording asks rather than
  states an absence, and no wording trips the screen in
  `src/corporate_memory/question_screen.py`. The screen reuses the personal
  capture screens (health, beliefs, sexual orientation or gender identity,
  politics, union membership, ethnic origin, criminal record, plans to leave a
  job, secrets) and adds compensation, HR, performance, legal, one client or
  engagement ("this customer", "the client's…", "for the X POC"), and an
  individual (a he/she pronoun, an e-mail or @mention, a "First Last's", or the
  full name or surname of a user of the instance). It is deterministic and makes
  no LLM call. The person must not be one of its askers, must be inside their
  memory domains (`audience_for(user).domain_ids`) when the question has a
  confirmed domain, and must be inside the reach of **every** signal behind it:
  a `personal` signal reaches nobody; with groups that keep their own knowledge
  listed, a signal reaches its author's listed group (or everyone when the
  author is in none, nobody when in several); otherwise a `team` signal reaches
  the members of its author's groups and any other signal everyone. It matches when the
  conversation's Conversation Topic is one of the question's, or the person's
  message is close to the question's wording (cosine of at least 0.70 with
  bge-small or 0.57 with bge-m3, `SAME_TOPIC_COSINE` in
  `src/ingest/embeddings.py`; lexical overlap of at least 0.3 without
  embeddings).
- **Limits.** One offer per conversation (a unique index on
  `memory_question_asks.chat_id`), three asks per person in seven days counted
  across chat and the inbox, never a question the person asked in the last
  seven days or ever said **Not me** to, and none for a person who turned
  offers off (`user_preferences.question_offers`,
  `PUT /api/me/preferences/question-offers`, Settings → Memory).
- **Access is checked again** whenever an offer is shown or answered: an
  unanswered offer whose question no longer reaches the person (domain or group
  access changed, or the screen now blocks it) is hidden and refuses an answer
  (`404 ask_not_found`).
- **Answer** goes through `answer_open_question` exactly like an admin's
  answer, which takes a per-question advisory lock without waiting
  (`pg_try_advisory_lock`), so two people answering at once get one accepted
  answer and one `409 question_decided`, and no request holds a pooled
  connection while it waits: a confirmed `user_taught` signal with origin `open_question`, then a
  proposal, its checks and the approval policy. Nothing is applied directly.
  **Not me** records the decline; ignoring the line records nothing.
- **The ledger** is `memory_question_asks`, one row per ask with its channel
  (`chat` or `inbox`), so the inbox asks share the weekly cap and the
  exclusions; `match` says how a chat offer matched (`topic`, `embedding`,
  `lexical`) and `routed_as` whom an inbox ask went to (`metric_owner`,
  `teacher`, `curator`, `admin`). `expire_before(cutoff, channel=…)` closes
  unanswered asks as `expired` and returns them. Loop health (`GET /api/memory/pipeline`, `agnes admin memory
  pipeline`) reports `question_offers`: asked, answered, not me and
  unanswered in the window, null while the switch is off.

Audit actions: `memory.question_offer_requested` (params say whether one was
offered), `memory.question_offer_answered`, `memory.question_offer_declined`,
`user.question_offers.update`.

### Other additions

- `GET /api/memory/proposals?action=<create|update|retire|resolve_conflict>`
  (`agnes admin memory proposals list --action …`), and every summary carries
  its latest check `evaluation` and `retargeted_from`.
- `GET /api/memory/items/{id}/usage` (`agnes admin memory items usage <id>`):
  the conversations that used an item, with totals.
- An item's detail carries `evidence`.
- An approval records `edited_fields` on the proposal: which of title,
  statement, entities, audience and domains the reviewer changed.

## Decision cards (`memory_decision_offers`)

Behind the rollout switch `memory_decision_offers` (off by default, needs
`corporate_memory_v2` and `company_decisions`; Postgres-only; no LLM calls), a
person whose conversation is about an **Open Item** is asked to settle it with
a **Decision Card**. The server finds the item and writes the card; no other
person's words enter the model's context. Code: `src/company_decisions/
open_items.py` (finding and matching), `offers.py` (cards, answers, forwarding),
`app/api/decision_offers.py`.

- **Open items, per person.**
  - *Two answers:* an open conflict proposal (`resolve_conflict` or
    `conflict_item_ids`) whose contradicted items reach the person. Readings:
    A what memory says now, B the newer statement.
  - *A rule against a definition:* an active item the person receives that
    defines a glossary term or metric (name, display name or synonym) in words
    like "compute ARR as…", "ARR is…", "ARR source…", "definition of ARR". It
    is deterministic and matches the defining phrasing only, so an item that
    merely uses the term ("renewals are valued in ARR") is not one. Readings:
    A the definition, B the item.
  - *Not confirmed:* an active item with `verification` unverified or failing
    (Yes, No); under `approval_policy: review` also a waiting create or update
    proposal (Yes approves, No rejects).
  - Only organisation-wide memory (scope `all`), and metric definitions the
    person may read. Never an item the person taught (for memory items:
    `created_by` and the people behind its proposal; for a conflict, also the
    teachers of the contradicted items); screened with
    `question_is_offerable`'s word lists; an item already settled is gone for
    everyone. An item's key carries its revision and check state, or a digest
    of the proposal text, so an edited or newly failing item is a new
    question and a card never settles text its reader did not see.
- **When and how often.** After a finished turn in the person's own plain web
  conversation (same rules as question offers). The item matches when one of
  its terms appears as a whole word in the person's message, else on wording
  (the same cosine bar as question offers, lexical ≥ 0.3). Its terms are what
  the card is about: the definition's names for a rule against a definition,
  and, for two answers and for a fact nobody confirmed, the glossary or metric
  names in the card's subject plus the names one of its statements defines
  ("churn is counted from …"). A name that only appears in a statement, such as
  "customer" in a warranty rule, does not make every conversation that says it
  about the card; it still brings the owner of a metric it names into the
  card. One card per conversation, counting a
  question offer; three a week per person, counting question offers and inbox
  asks; never the same item twice in a week, never again after the person
  answered or chose Not me; off for a person who chose "Don't ask me about
  this". A card stays under its conversation until it is answered (the client
  keeps an open card visible after later turns and on reload, and never asks
  for one after a failed or stopped turn); when the same item comes up in a
  newer conversation, the open card moves there instead of a new one counting
  against the week. In web chat the card is a `ChatCard` that starts closed:
  the head (question, kind, **×**) and an actions row with **Answer**, which
  opens the readings and actions. **×** waits while an answer is being sent or
  an Ask someone note is typed. **×** hides it in that conversation only, remembered in the browser
  (`agnes.decision-offer.hidden`, keyed by conversation and offer); the offer
  stays open on the server, so it still counts for the conversation and can
  move to a newer conversation about the item.
- **Answering: an answer is binding only with the right to decide.** The
  card says which (`binding`). For an item in several domains that means
  every one of them. Answers to one item are serialised (a Postgres advisory
  lock), so two people cannot both record a decision.
  - *Two answers, rule against definition:* someone with decision rights for
    the item's domain (`rights.user_holds_rights`; admins for an item with no
    domain) records an active Company Decision in their name (title the
    subject, statement the chosen reading, the others in the rationale,
    sources the card and the items). Choosing the definition, or the newer of
    two statements, files retire proposals for the losing items
    (`contradictions.propose_retirements`); a conflict proposal is approved or
    rejected when the person curates its domain; the newer of two statements
    is never queued for retirement, since approving the conflict writes it to
    the same item. An open request that earlier
    card answers filed for the item closes, linked to the decision. Anyone
    else's answer is recorded as `answered` and opens a Decision Request
    routed to the domain's decision owners (or the admins), with the readings
    and who answered what; later answers vote on it (a conflict proposal's
    request is the memory-conflict request for that proposal). The item counts
    as settled once that request is decided.
  - *Not confirmed:* a Memory Curator of the item's domain, or an admin,
    settles it: Yes marks the item verified, No retires it; under review the
    waiting proposal is approved only while its text is still the one the
    card showed, and an approved fact is marked verified. Anyone else's
    answer is
    `answered` and goes to the curators (or the admins) as
    `decision_offer_fact_check`, linked to the item or the proposal; the item
    stays as it is.
  - *A later different answer* to a settled item is `disagreed`. For a
    decision it opens a review request (`origin = decision_review`, the
    decision as `origin_ref`) routed to the decision owners, so they have a
    step to act on; for a fact the curators get a fact check.
- **Ask someone.** Up to three colleagues with a reason: the metric's owner,
  the area's curators, the person whose job description covers the term
  (`directory_route`) and their manager, then the people who decide (decision
  owners or curators, else the admins); never the item's authors, who do not
  get the item. Nothing
  is sent before the click. The colleague gets a card of their own
  (`/settle/<offer_id>`): it moves into their next web chat conversation, under
  the first finished answer and ahead of any matched item, whatever the topic
  and outside the weekly limit (`match = asked`); it also goes through
  `share_notify.send_user_chat` (Telegram, Slack, Google Chat) when they linked
  one, and the inbox keeps a record (`decision_offer_asked`). No email. An ask
  whose item someone else settles first, or that waits more than 14 days, is
  closed when it would be shown. Whatever the colleague does (an answer, Not
  sure, Not me, turning cards off, or the ask closing) resolves their inbox
  notice and tells the person who asked (`decision_offer_answered`), linked to
  the decision or the request.
- **Claude Code** (`memory_decision_offers_claude_code`, also off). In an
  Agnes workspace a Stop hook (`agnes hook open-items`) matches the person's
  last prompt and Claude's answer against a local cache of their open items
  (`agnes open-items refresh`, run by `agnes update` and in the background
  once the cache is an hour old; written per account and server, cleared on
  sign-out and when the server answers 401, 403 or 404) and prints one hook
  `systemMessage` with the readings and a settle link. The hook makes no
  network call and sends no prompt text; it records the showing in the
  background (`POST /api/decision-offers/claude-code/shown`) so the limits
  hold. There is no CLI answer on purpose: Claude Code auto-allows `agnes`
  commands, so settling stays a click in the browser.
- **Tracking.** `GET /api/memory/pipeline` gains `decision_offers {shown,
  settled, answered, disagreed, not_sure, asked, not_me, stopped, closed, open,
  median_hours_to_settled}`, null while the switch is off;
  `agnes admin memory pipeline` prints a "decision cards" line.

### Decision cards under Brain autopilot

With `brain_autopilot` on, decision cards are on without `memory_decision_offers`
(still needing `corporate_memory_v2` and `company_decisions`), and they become the
way people settle conflicts. Code: `open_items.collect` and `offers.py`, both
reading the switch on every call.

- **No "not confirmed" kind.** Nothing waits for a check or a reviewer, so
  unverified items and waiting proposals are never cards. "Two answers" and
  "a rule against a definition" stay.
- **Who gets the card: the people behind both sides.** A card goes to the
  parties of the item and to no one else: the people behind each side (for two
  answers, the teachers of the contradicted items on side A and the proposal's
  author and evidence people on side B; for a rule against a definition, the
  item's or proposal's people on side B) and the owner of every metric the item
  names (`metric_owner_ids`, from `metric_owners`). Domains play no part: the
  domain filter on proposals is skipped and requests carry no domain, so they
  route to the admins. A party gets the card only when the conversation is on
  the item, matched the same way as without autopilot (`term`, `embedding`,
  `lexical`); the weekly limit and "Don't ask me about this" still hold. For
  two answers that come from a conflict proposal, a party who is not
  discussing it hears of it from the Brain page comment that tags them, and
  the admins from the memory-conflict decision request. A rule against a
  definition has neither: like without autopilot, it is asked about only on
  topic. A colleague asked
  through Ask someone can still answer: their answer is a vote.
- **Binding.** An admin's or a named metric owner's answer settles the item.
  Any other answer is a vote, and it settles the item when both sides agree:
  every side with people has at least one of them answering, and every party
  who answered picked the same reading (`agreed_reading`). A side with no
  people (a glossary definition, an item whose teachers are unknown) is
  satisfied only when the chosen reading is its own, so the other side has to
  concede. The decision's rationale names who agreed.
- **On settle.** A company decision is recorded; the conflict proposal is
  approved (the newer statement wins) or rejected (memory wins) with full
  authority, which closes its memory-conflict request; every losing item is
  retired at once, not queued as a retire proposal; and a Brain pages sync is
  queued so the page drops the disagreement.

## Re-checks and staleness (M6)

A memory item's adopted checks are run again, so an item that stopped being
true, or stopped changing the answer, reaches a reviewer. A **Memory
Re-check** runs only the baseline arm: the check runner's chat session
receives the delivered bundle, which already contains the item, and no
overlay. It shares M4's runner identity, `CHECK_RUN_LOCK` and daily budget,
so re-checks and proposal checks never run at the same time and
never spend more than `check_daily_budget_usd` between them.

**When an item is due.** An active item with at least one active check is
due when a re-check was requested, or when `recheck_interval_days` (default
`14`; `0` turns scheduled re-checks off) has passed since it was last
checked, or since it last changed. Requests come from two places:

- a reviewer approved a proposal after editing its statement: the adopted
  checks were verified against the unedited text, so the item is re-checked
  within the hour instead of within the interval, and its `verification` is
  `unverified` until then;
- a supporting Kai note was withdrawn and the item keeps other support
  (`withdrawal.withdraw_evidence` → `recheck_items`;
  `sync_kai_memory` reports `rechecks_requested`).

**The job.** `corporate-memory-recheck` runs hourly on Postgres instances
with `corporate_memory_v2.enabled` on. Like every scheduler row it is
re-derived every minute, so it appears within a minute of the switch going on
and disappears when it goes off, with no restart; a run that starts after the
switch went off returns `skipped`. A tick re-checks at most three items,
running every active check of each `check_runs_per_arm` times, within a
780-second budget, so a verdict always covers all of the item's checks. It registers only on processes with a chat runtime, like
`corporate-memory-check`.

**What a verdict does.** Each re-check is a `memory_check_evaluations` row
with `trigger = 'recheck'`, `item_id` and `item_revision` (no
`proposal_id`); the proposal path never sees these rows.

| Verdict | Evaluation | Item `verification` | Then |
|---|---|---|---|
| every check passed every run | `verified` / `recheck_passed` | `verified` | not due until the interval passes again |
| a check never passed | `unverified` / `recheck_failed` | `failing` | one `update` proposal, unless one is already open for the item |
| a check passed some runs | `unverified` / `recheck_flaky` | unchanged | not due until the interval passes again |
| an attempt errored, the budget ran out, the lease or deadline ran out | `unverified` with that reason, or paused and resumed next tick | unchanged | the item stays due and keeps its request |

The `update` proposal carries the item's current statement unchanged, the
reason "its memory check stopped passing: <question>", and one `recheck`
evidence row per failing check (`source` `memory_check`, `thread_id` the
evaluation id, the check's question, and "<passes>/<runs> passes; expected:
…"). It is created `unverified` and is never sent to memory checks: checking
an unchanged statement would only fail again. The reviewer edits and
approves it, or rejects it and retires the item from its page. `recheck`
evidence is never support for a revision.

An item in a staff-only domain is re-checked like any other, with its domains
added to the re-check session.

An item addressed to a group, in no domain, or whose every domain has been
deleted and is not shared with everyone, is never re-checked: the runner cannot act as the group,
and no reader receives the item. Such an item gets one `unverified`
evaluation per revision (`audience_not_checkable` for a group item,
`domains_deleted` when every domain it names was deleted, `no_domain` when it
names none) and is never proposed for
update on that basis.

**Items applied without a check** (`memory_check_backfill`, off by default).
An item applied without memory checks is never due, because only items with
an active check are. With the switch on, a tick that has fewer than three
items due, did not stop on the budget, and still has room in today's check
budget drafts checks for one such item: active, shared with everyone or a
group, no active check, changed longest ago. That includes an item whose
checks were all retired, which is the same gap. Items the runner cannot read
as their audience are skipped when the item is picked, so a group item comes
back once group checks can read it. The tick reads candidates 20 at a time,
at most 200, until it finds one it can read. Drafting uses the proposal path's drafter with the
item's statement as the claim and the item as the expected source, at most
two checks. They are stored with origin `authored` and `created_by`
`memory-check-backfill`, and the item's re-check is requested, so the next
tick runs them through the table above: a failing check files the usual
`update` proposal for a person. When drafting returns no check, the item gets
one `unverified` evaluation with reason `checks_not_drafted` at its revision
and is not tried again until it is revised. A format error or a refusal is
an answer and counts the same; a timeout, rate limit or other model error
records nothing, and a later tick tries the item again. What it spends: one drafting
call (`memory_check_draft`) per item, counted in `check_daily_budget_usd`,
then the re-check's own attempts. At most 24 items a day, with one per
hourly tick. The tick's stats report `checks_backfilled`,
`checks_not_drafted` and `check_draft_errors`.

**Staleness.** Each tick also proposes retiring active items that nobody
received or retrieved, and no re-check verified, for `stale_after_days`
(default `90`; `0` turns it off), and that changed no later than that. At most
ten such `retire` proposals open per tick, each with the reason "not used
and not re-verified in <N> days" and no evidence. An item with an open
`retire` proposal, or one rejected within the window, is skipped. `auto`
never applies `retire`, so a person decides each one.

## The fast path

Without it, a correction waits for the conversation to go quiet (5 minutes for chat, 30 for telemetry), then
for the next analysis sweep, then for the hourly improvement run: hours end to end. With the `brain_fast_path`
switch on:

1. **Score.** When a chat turn ends (`app/chat/manager.py`, the `done` frame) or new telemetry events are
   stored (`app/api/otlp.py`, `app/worker/otlp_inbox_drain.py`, after a 30-second delay), a `brain-fast-path`
   job (`app/worker/kinds_brain_fast_path.py`, light lane, one queued job per conversation) scores every
   message of the person not scored before. The window is the message (first 2,500 characters) and Agnes's
   answer before it (last 1,200 characters). `src/corporate_memory/fast_path.py` embeds both with the
   built-in model (`embed_builtin_texts`) and applies the logistic head trained for that model, from
   `src/corporate_memory/fast_path_heads/<model>.json`: the message vector plus the cosine between message and
   answer. No model call. A head ships for each built-in model, `bge-m3` and `bge-small`. The classifier always
   embeds with the built-in model, also when search uses an embedding endpoint; when the built-in model is not
   available, nothing is flagged and the reason is logged. The what-if counts only scores from the current
   head, so a model switch does not mix the two heads' scores.
   Measured on the same labelled messages, at the 0.9 catch target bge-m3 analyses 42% of conversations early
   and bge-small 45%; per message bge-small is weaker (catches 47% of corrections when 10% of messages are
   flagged, bge-m3 63%), English and Czech alike.

   **Decision model scorer.** With the `brain_fast_path_scorer` switch set to `decision_model`, a decision
   model scores the message instead: one call per message (up to four at once) to the server in
   `decision_model.url` with Kev's `/v1/systemone` API ([Decision model](#decision-model) below). The state is
   the trained layout: `previous_assistant_answer` (the last 1,200 characters of the answer, or
   `(none: this is the first message)`) and `person_message` (the first 2,500 characters with Claude Code's
   system blocks removed). It asks the three questions the model was trained with and takes the probability
   of `any` as the score. The questions and the cutoffs ship in `fast_path_heads/<decision_model.model>.json`
   (`kev-latest.json`: Keboola's Kev-4B fine-tuned on Agnes corrections, temperature 4); a model name with no
   file there records every message as skipped (`no_head`). A failed call is recorded on its message as
   `decision_model_<reason>` (`unavailable`, `refused`, `too_long`, `no_token`, `host_not_allowed`,
   `not_configured`, `address_refused`, `out_of_time`, `bad_answer`) and that message is not flagged; the sweep
   still analyses the conversation later. One job scores at most the newest 16 messages; older unscored ones
   (the history of a conversation the fast path first sees) are recorded as `decision_model_backlog`. Each call lands in the LLM call ledger at $0 under workload `corporate_memory`, purpose
   `fast_path`, provider `decision_model`. Measured through the served model on 2,607 held-out messages of
   308 conversations: the 0.9 catch target catches 90% of the conversations with a correction while flagging
   7.5% of the other messages, against 59% caught at 7% for the bge-m3 classifier on the same people.
2. **Flag.** The head stores a score cutoff per catch target, measured on labelled conversations.
   `corporate_memory_v2.fast_path_catch_target` (default 0.9) picks the cutoff: the share of conversations
   with a correction or a taught fact that should be caught. Each conversation's messages are scored on their
   own, so one conversation can be flagged several times and most are never flagged.
3. **Analyse now.** A flagged conversation is analysed at once (`analyse_chat_now` for chat, the analyst
   `FacetsProcessor` for telemetry), with the same extraction and capture as the sweep. Session analysis still
   decides whether there is a fact.
4. **Propose and check now.** A `corporate-memory-improve` job with payload `only: conversation` (priority 10,
   its own budget) runs `improve_conversation` on that conversation's signals only, and the new proposals are
   sent to checks at once. When the capture is not complete yet, it waits 30 seconds, up to ten times.
   Approval follows the instance's policy unchanged. With session sensitivity on, the early analysis waits
   for the rating (one minute, up to fifteen times) and then leaves the conversation to the sweep.

Two things keep the steps after analysis fast. The improvement agent keeps candidate vectors in the worker
process (`_cached_builtin_embed` in `retrieval.py`), so only the first run after a restart embeds every item;
and a requested check run that finds another run in progress tries again every 30 seconds instead of waiting
for the 10-minute tick (`kinds_memory_checks.py`). A check that waits for the daily check budget still waits
for the budget's reset.

The sweep keeps running. A chat conversation that ends right after the early analysis is not analysed
again (its facets are cached on `conversation_end`); a conversation that goes on is analysed again at its
end, and so is a telemetry session.

Every score lands in `fast_path_decisions` (source, thread, message index, score, cutoff, language, latency,
job, and for the flagged message the early analysis time, its signals and its proposals). The `fast_path`
section of loop health (`GET /api/memory/pipeline`, `agnes admin memory pipeline`) reads it with the
`user_corrected` and `user_taught` signals that session analysis stored in the window:

- **Catch rate**: of the scored conversations where analysis found a correction or a taught fact, the share
  the fast path flagged; per corpus and per detected language.
- **Precision**: the share of early analyses that found one.
- **Comparison**: for each early analysis followed by a later full analysis of the same conversation, the
  corrections and taught facts both found, only the early one found, and only the later one found (matched by
  kind and subject words). This is the measure for running analysis only on flagged conversations one day.
- **Speed and cost**: median minutes from the score to the early analysis and to the proposal, proposal
  statuses, the model cost of the fast path's jobs, and the classifier's latency.
- **What if**: for each catch target the head knows, the share of conversations it would have analysed early
  and the share of corrections it would have caught.

### Decision model

A decision model answers yes/no questions about a text with a probability. Agnes calls one over Kev's
`/v1/systemone` API: `POST <decision_model.url>/v1/systemone` with `{"model", "state", "questions": {name:
{"type": "noul", "instructions"}}}` and reads `answers.<name>.noul`. The client is `src/decision_model.py`,
shared by the fast path and session sensitivity: one reused HTTPS connection pool per address, at most eight
calls at once per process (a call waiting for its turn never starts after its run's deadline), three retries on
429, 5xx and network errors, `decision_model.timeout_s` per call.
Settings: `decision_model.url` and `decision_model.model` (both read on every call); the bearer token is the
vault row `decision_model/token`, set with `agnes admin decision-model-key set` and tested with
`agnes admin decision-model-key status --check`. The host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`.
Any server that speaks the API works: an on-premise customer runs Kev's own `kev.serve` with the released
weights on their GPU and points `decision_model.url` at it. The fast path's cutoffs belong to one trained
model: for another model, measure cutoffs on labelled conversations the way
`scripts/train_fast_path_head.py` does (best score per conversation, quantiles over the conversations with a
correction) and ship them as `fast_path_heads/<model>.json` with `"scorer": "decision_model"`, the questions
and the `question` whose probability is the score.

Retrain a head with `scripts/train_fast_path_head.py <examples.jsonl> --model <model>`: one JSON line per message with
`conversation`, `user`, `prev` and `label` (1 for a correction or a taught fact). It embeds with the
built-in model (or reads `--embeddings`), measures the cutoffs with five folds grouped by conversation, fits
the head on everything and writes `src/corporate_memory/fast_path_heads/<model>.json`. The head holds weights and
cutoffs only, no text. Train it on Keboola's own conversations; customer text never leaves an instance.

## Brain autopilot

With the `brain_autopilot` switch on (rollout, issue #8420), company memory runs without a person before
storing. Off, every step below behaves as described in the rest of this document.

1. **Propose at once.** When capture stores signals of a conversation and company signals wait in it
   (`unconsumed_conversation`), `improve_at_once` (`src/corporate_memory/autopilot.py`) queues
   `enqueue_conversation_improvement` for it, from the three capture callers: chat facets and the fast-path
   facets job (`app/worker/kinds_session_facets.py`) and analyst uploads (`services/session_processors/facets.py`).
   The hourly `corporate-memory-improve` run stays as a sweep. With session sensitivity on, a conversation the
   fast path flags is rated at once: the `brain-fast-path` job queues `session-sensitivity-rate` for that one
   conversation (`enqueue_rating_now`, payload `source` and `thread_id`), which rates it even inside the quiet
   window and counts that rating as final (a later message makes it due again), and checks again every 20
   seconds (up to 15 minutes) instead of waiting for the 10-minute sweep. A conversation the rater holds stops
   the fast path at once. The judge never decides a proposal whose evidence is not visible yet (a rating not
   final); the next sweep judges it.
2. **No domains.** The improvement run offers no memory domains: the prompt leaves out the domain rules
   (`DOMAIN_RULES`, also stripped from a custom policy text) and the `Memory domains` list, and the
   structured output has no `domain_ids` (`DECISION_SCHEMA_WITHOUT_DOMAINS`). Knowledge groups and team hints
   are not read, so no `scope_held`, no team choices and no team pick: the scope is `all`, or the target item's
   scope for an update or a conflict. A Kai note keeps its connection's domains, and an update keeps its
   target item's domains. Domains already stored on items are kept, so turning the switch off restores them.
   With `corporate_memory_v2.autopilot_reach: everyone` (`src/corporate_memory/reach.py`) an update or a
   conflict whose target item is kept for a group is proposed for `all` too, unless the proposal is in a domain
   listed under `corporate_memory_v2.sensitive_domains` (matched by id, slug or name) or its title or statement
   holds a secret (`secret_findings` in `src/store_guardrails/static_scan.py`). The default `groups` keeps the
   target's scope.
3. **No checks.** `checked_target_kinds()` leaves out memory proposals, so `request_memory_checks` queues
   none and the `corporate-memory-check` job checks only skill proposals (skipping when there is nothing else to
   check); re-check requests and the `corporate-memory-recheck` job are skipped; the auto-apply sweep of verified
   proposals does not run.
4. **The judge.** Right after a proposal is written or gains evidence, `settle()` calls
   `src/corporate_memory/ai_judge.py`: one structured-output call (`memory_autopilot_judge`, workload
   `corporate_memory`, model `corporate_memory_v2.model` through `build_memory_extractor`) with the proposal,
   its evidence quotes, the stored item it changes, the five nearest stored items and the agreed definitions
   it names, answering `{approve, reason}`. It says no when the change is not company knowledge, is not
   supported by the person's own words, is a one-off detail of one task, is sensitive, or looks planted. A
   named person's work role, ownership, responsibilities, team or work location is company knowledge; their
   private life, health, performance, pay, HR matters or contact details are sensitive.
   A yes goes through `review.decide` as `approve` by the system actor `agnes-autopilot` (shown as Agnes,
   `policy_decision` `auto`); a no closes it as `rejected` with the reason in `decision_note`. Both are
   audited as `memory.proposal_decide` with `decided_as` `autopilot`. When the judge says no only because the
   statement goes beyond the person's own words (`beyond_words`), one more call (`memory_autopilot_trim`)
   shortens it to what their quoted words state, and the judge decides again: a yes stores the shortened
   statement as an edit, with the note "Kept only what the person said."; a no rejects it. When it says no
   because an update leaves out part of what the stored item says (`drops_stored`), one call
   (`memory_autopilot_repair`) rewrites the update to keep the stored item plus the person's change, and the
   judge decides again ("Kept what the stored fact already said."). An update is judged
   on what it adds or changes, not on what the stored item already says. Under the switch the proposal prompt
   also tells the improvement agent to state only what the person said (`OWN_WORDS_RULE`). It covers create,
   update and retire;
   the policy rules that otherwise make retire wait and want one domain do not apply. A model error leaves the
   proposal open for the next sweep: the hourly run judges up to 20 open proposals, oldest first.
5. **Still with people.** `held_for_people` keeps these out of the judge: a conflict (`resolve_conflict` or
   `conflict_item_ids`), which also gets its decision request (`file_for_proposal`) once it passes the
   contradiction screen (below); a proposal naming an agreed
   metric or glossary term (`defined_terms`); one that widens an item's scope, except a widening from a group to
   everyone under `autopilot_reach: everyone` that is in no sensitive domain, holds no secret and does not touch
   an item from a private conversation (`reach.widening_allowed`); an admin-only proposal; a
   promotion of a personal note; one passed to its owners; one whose source files are unknown to the
   restricted-source manifest. `review._policy_allows` applies the same rule when the actor is
   `agnes-autopilot`.
   **Settled by agreement** (`src/corporate_memory/agreement.py`). Every time a conflict is touched (a new
   report joins it, or the sweep reaches it), `settle_by_agreement` collects what each person said against the
   stored item: the statement on each of their live evidence rows of the open conflict proposals, plus each
   `other_versions` entry a later report added while that person's evidence on the proposal is still live (a
   withdrawn or held report stops counting). People who taught the stored item count for it, unless they now say
   something else; for a revision applied by agreement only the recorded `backers` (person and proposal) whose
   evidence is still live count. Only when at least 2 people stand against the stored item, and more than stand
   behind it, is one model call (`memory_agreement_versions`) made to group their statements into versions (the
   same answer in other words is one version); identical wordings, compared exactly apart from whitespace, need
   no call. A person the grouping puts in two versions counts for none. The inputs, including the ids of the
   live evidence rows, are fingerprinted (payload key `agreement_checked` on the oldest conflict), so an
   unchanged tie or a refused draft is not checked again until someone reports anew. The grouping reply is kept
   under the same fingerprint (`agreement_grouped`), and a sweep makes at most `limit` agreement model calls
   (grouping and screening); a check that runs out is deferred, not refused, and the next sweep resumes it from
   the kept grouping. The version with the most people wins when it has at least 2
   (`MIN_PEOPLE`), more than the stored item and more than every other version: a proposal that states it is
   approved as `agnes-autopilot` with `policy_decision` `auto`, as its own drafted statement, which must have
   been screened in exactly this wording (payload key `agreement_screened_statement`; an edited draft is
   screened again first), and the payload key `settled_by_agreement` (`{people, stored, note, backers}`, every
   live person and proposal pair behind the winning version), which lifts the conflict hold for that one
   decision. The approval runs in one transaction that takes the locks in the order a person's approval does
   (decision request, proposal, items) and gives up when the item's revision changed or a person settled it
   since the versions were counted. Any other open
   conflict proposal on the item is rejected with a note naming the winner, and each decision request closes
   with "Settled by agreement: …". One person against the stored item, a tie, or fewer people than the stored
   side changes nothing. Once a person decided a conflict about the item in review (an applied or rejected
   conflict proposal that targets it or lists it in `conflict_item_ids`, with `policy_decision` `review`, not
   decided by Agnes, with or without a decision request; one indexed existence check),
   Agnes never settles that item by agreement again; new versions go to people.
   **Answered questions** (`src/corporate_memory/answered_questions.py`). After Agnes stores a fact, and in each
   sweep for facts of the last 14 days checked before the latest ask of some open question (the proposal's payload
   key `questions_checked_at`, the time the questions were loaded; at most 100 facts examined a sweep, least
   recently examined first by their own key `questions_examined_at`, among current active revisions only, and
   at most 20 of them judged; while an open question has no stored vector yet, the checkpoint stays just before its last ask, so the next sweep checks it again with its vector), the open knowledge questions worded like the fact (at least two shared content words and
   40% of the question's, at most 3), plus the 3 open questions closest in meaning (stored embedding, cosine
   0.50 or more), each get one model call (`memory_question_answered`, workload
   `corporate_memory`) with the question, the fact and its 2 nearest stored items. A yes for this fact closes the
   question group as `answered` by `agnes-autopilot`, with the model's sentence as the note. The embedding only
   picks candidates; the model call decides, because statements that disagree sit close together.
   The sweep answer counts `questions_answered`.

   **Stored vectors of open questions and gaps** (`src/corporate_memory/item_vectors.py`). The hourly improvement
   run (not the direct tick) writes each open question group's subject and each open source gap's
   `"{title}. {statement}"` into the search index as kinds `memory_open_question` and `memory_source_gap`
   (`search_documents`, unchanged text skipped by `content_hash`, closed items removed) and embeds the missing
   ones with the search embedding model (`embeddings_config()`: the `search.embeddings` endpoint, else the
   serving built-in model) for up to 120 seconds a run (`search_vectors`, keyed by the model fingerprint); a
   backlog fills over a few runs and a model change refills by itself. Only a `bge-m3` model is used, built in
   or behind the endpoint, because the thresholds were measured on it (cosine 0.50 for closing, 0.75 for merge
   suggestions, brain-next 1 Dec 2026); with another model or no embedding source every shortlist stays
   words-only. An item without a vector yet is simply not shortlisted by meaning.
   The same vectors add close-in-meaning groups and gaps to `suggested_merges` on the admin lists. With
   `memory_gap_merge_complete_linkage` on, a gap close in meaning is offered only when it matches every gap
   already offered, by words or by meaning. The question inbox keeps to word look-alikes: a match by meaning
   alone never counts as covered by another person's pending ask.
6. **No card for a company note.** In web chat the agent's `remember` call with `scope=organization` is allowed
   without an approval card (`approval_policy.autopilot_remember`, grant `brain_autopilot_remember`): the note is
   queued as a suggestion the judge decides, and the turn ends at once instead of waiting up to 5 minutes for a
   click, which held back analysis of the correction.
7. **Clearing a backlog.** `POST /api/memory/autopilot/runs` (admin, `{"limit"}` up to 200) and
   `agnes admin memory autopilot run` judge the open memory proposals now; the CLI repeats the call until none
   is left. With `{"rejected": true}` (`--rejected`) the run reopens up to `limit` proposals Agnes rejected and
   judges them again, for example after a change to the judge.
   Under `autopilot_reach: everyone`, `settle()` rejects a create or update whose title or statement holds a
   secret before any model call ("It holds a secret…").
   **Widening what is already kept for a group.** `POST /api/memory/autopilot/widenings` (admin, `{"dry_run"}`)
   and `agnes admin memory autopilot widen [--dry-run]` give every active item kept for a group a new revision
   for `all` (`created_by` `agnes-autopilot`, no proposal) and set `scope` to `all` on every open memory
   proposal kept for a group, so applying it does not narrow the item again. Items and proposals in a sensitive
   domain, holding a secret or what reads as a credential (`may_hold_credential`: a password, key or token
   followed by a value, a URL with a password), from a private conversation (`private_source_at`) or linked to a
   deleted domain are listed under `kept` with the reason. The new revision keeps the current revision's
   `proposal_id` (so evidence withdrawal still judges its wording) and its SharePoint source files; each item is
   locked and re-read first, so a revision written meanwhile is never overwritten (the item waits for the next
   run). Each change is audited as `memory.reach_widened`, the call as `memory.reach_widening_run`.
   It answers `404` while `brain_autopilot` is off and `409` `autopilot_reach_is_groups` while the setting is
   `groups`. Re-running it changes nothing that already reaches everyone. The next `brain-pages-sync` puts
   the widened items on the company Brain's pages.

8. **One contradiction per disputed fact.** Both the fast path and the session-analysis path reach the same
   code: when the improvement agent decides `resolve_conflict` on a stored item, the proposal is a memory
   proposal whatever kind the signal had (`_as_contradiction` in `improvement_agent.py`), so a statement read
   as a `source_gap` no longer lands in the Source gaps queue. Before writing a new one, `_joined_conflict`
   looks for an open contradiction about any of the same items (`open_conflicts_about`, keyed on `target_id`
   and `conflict_item_ids`, which also place it on its Brain page). Under the switch it joins only one that
   is already held for people (screened, or with an open decision request: `conflict_reports.is_held`), so a
   report never rides on a contradiction the screen may still drop. It joins only when every item it disputes
   is already on the open one (`covers`), so the open one's items, card key and settling stay as they were;
   a report that names more items stays a contradiction of its own. The report attaches as evidence, so its
   person becomes a party and gets the card. A statement that differs from the open one's, from a person not
   already on it, is kept in `payload.other_versions` (`note_version`, under the proposal's lock, at most 5)
   and shown on the decide page under the new side as "Also said", but only when that conversation used no
   files the restricted-source manifest guards (`shareable`), because voters see it. An `attach` the model
   picks from a source-gap signal to an open contradiction is honoured the same way; the screen reads the
   first eight evidence quotes that are not withdrawn. Settling closes the one proposal and its one decision request.
9. **The contradiction screen.** The first time `settle()` meets a contradiction that is not yet held, one
   call (`memory_autopilot_conflict_screen`, `ai_judge.screen_conflict`) applies the judge's rules
   (`JUDGE_RULES`) plus two of its own: a guess ("I think", "maybe") and a statement that does not actually
   disagree with the stored item are dropped. It never decides which side is right. A no rejects the proposal
   as `agnes-autopilot` with the reason (`review._autopilot_allows` lets Agnes reject a held conflict only while
   it is unscreened); a yes sets `payload.conflict_screened` and files the decision request. Under the switch
   `file_for_proposal` files only a screened contradiction, and `open_items` offers cards and the Brain page
   comment only for one, so neither a card answer nor a page link can skip the screen; a contradiction already held through an open request is marked
   screened on its next settle. A
   contradiction whose stored item is no longer active is rejected without a call. A model error leaves it
   for the next sweep.
10. **Repairing misrouted contradictions.** Each autopilot sweep (hourly, and `agnes admin memory autopilot run`)
   first runs `conflict_reports.repair_misrouted`, oldest first. An open source gap with `action`
   `resolve_conflict` is merged into a held contradiction about the same item (destination locked and
   rechecked, its items covered, evidence moved, status `merged`, its statement noted as another version), or, when there is
   none, turned into a memory proposal in place (`move_to_memory`, gap-only payload keys dropped) and screened
   at once, before the next gap is looked at. Each of those screens counts against the run's `limit` and
   deadline, and the gaps left count in `remaining`, so the CLI keeps going until none is left. It is idempotent; the run's `repaired` field lists what it
   changed.

Delivery without domains and conflict cards are separate parts of the same rollout.

## Capture under Brain autopilot

With `features.brain_autopilot` on, the signal pass (`src/corporate_memory/signal_pass.py`)
keeps every `user_corrected` and `user_taught` signal it can ground in something the user
said. Other kinds, and every kind with the switch off, are checked exactly as before.

- **Quote matching.** A quote that fails the word-for-word check against the excerpt is
  matched against every user turn of the whole conversation, the excerpt's first. Words are
  compared case-folded with punctuation and quote marks removed, and a window of the turn
  counts when its text is at least 90% similar to the quote (`FUZZY_QUOTE_RATIO`). The
  stored `evidence_quote` is then the matching words of the user turn, not the model's
  wording, so the re-read check in *Evidence a new prompt version no longer supports* finds
  it, and that turn joins `evidence_turn_ids`.
- **Fallback quote.** A quote that matches no user turn, or is under three words, is replaced
  by the text of the signal's own user turn, whitespace collapsed and cut at a word boundary
  to 400 characters (`MAX_FALLBACK_QUOTE_CHARS`). A short correction such as "No, is_bench."
  is kept with its whole turn as the quote. The signal is dropped for its quote only when none
  of its cited turns is a user turn.
- **Empty statement.** An empty statement gets one more call (`memory_signal_repair`) with
  the same excerpt and a stricter instruction appended to the system prompt
  (`repair_instruction` in `signal_prompt.py`): what a user corrects or teaches is knowledge
  even when short. It may still return an empty statement for a one-off detail of the task
  or deal, a formatting preference, or table availability and access; only then is the
  signal recorded as `dropped:empty_statement`.

The number check (`unsupported_number`) and the 600-character limit still drop.

## Loop health and Impact (M6)

`GET /api/memory/pipeline?days=7` (`agnes admin memory pipeline [--days N]
[--json]`) and the *Loop health* tab show, for the window:

- **Runs** of `session-facets`, `corporate-memory-improve`,
  `corporate-memory-check` and `corporate-memory-recheck`: queued and running
  counts and the last ten runs with their counters and error;
- **Cost** of the `corporate_memory` LLM workload per purpose, and today's
  check spend against the budget;
- **Signals** by kind and origin;
- **Memory signals from conversations**: every knowledge-signal reference
  session analysis found in conversations captured in the window (`refs`),
  split into buckets that add up to it: stored as a memory signal (`stored`),
  a `knowledge_missing` reference stored as an Open Knowledge Question
  (`questions`), dropped by the signal pass, by reason (`dropped`), on a
  capture waiting for a retry (`pending`) or given up after three failures
  (`abandoned`), and on a capture stored before each reference's outcome was
  recorded (`untracked`, which drains as those captures leave the window).
  All of these count references; `pending_conversations` and
  `abandoned_conversations` count the captures themselves. A failed store
  whose cause is a Postgres deadlock, a serialization failure or a dropped
  connection (`src/db_transient.py`) leaves the capture pending without
  spending one of its three attempts; any other failure spends one;
- **Open memory proposals whose evidence no stored signal backs**
  (`unbacked_evidence`): the count of open memory proposals (source gaps never auto-apply, so they are left out) with live `signal`
  evidence that matches no stored signal of its conversation by kind and
  normalized statement, and the oldest hundred of them by id, subject and
  status. This is the review list for evidence the signals prompt 3 → 4
  re-read orphaned (see *Evidence a new prompt version no longer supports*);
  look at every proposal on it before an instance moves to
  `approval_policy: auto`;
- **Reviewer judgement** per signal kind: memory proposals approved as they
  were, approved with edits and rejected in the window, and those still open;
- **Embeddings**: on, or the lexical fallback (spec §10 criterion 8);
- **Kai notes**: active and withdrawn.

`GET /api/memory/impact?days=14` (`agnes admin memory impact [--days N]
[--json]`) and the *Impact* tab give criterion 7's numbers: proposals
created in the window, the share approved (applied ÷ decided), the share
verified (verified ÷ checked by their memory checks), items delivered, and
the chat and analyst conversations an item reached with their success
rate (session analysis's `task_succeeded`). Beside them is the success rate
of conversations no item reached: those in the same Conversation Topics
when topic clustering has an active run (`basis: same_topics`), otherwise all
conversations (`basis: all_conversations`), labelled on the page. This is not
a measure of effect, because who an item reaches isn't random; memory checks
test whether an item changes the answer. The comparison is listed per Topic and rolled up to
Category and Theme, by durable taxonomy node, so it holds across refits
(`docs/session-analysis.md` → *Impact per node*). An analyst corpus with no
recorded usage in the window is shown as not attributable yet and left out
of the comparison. Both routes are admin only; on the DuckDB app-state backend
they answer the typed `501`.

`compute_impact` and the taxonomy's node impact count only interactive conversations
on both sides: those `started_by_sql` classifies as `person` with a `turn_count` above 0. Automated
runs (schedule, webhook, delegation, event and task triggers, delegated chats), API runs and
notification feeds with no turn are left out. `session_facets.agent_id` cannot serve as the marker,
because ordinary web chat runs on the default agent and carries it too. Counting them would flag a node
only because scheduled runs that get no items succeed at a different rate from chats
that get every item. The response carries `interactive_only: true`, and the page's comparison note
says so.

Both responses carry `honest_numbers: true` and the page reads them:

- `items_reached` counts the distinct organisation items with any usage row (delivered,
  returned by a search, cited) in exactly the conversations `conversations_attributed` counts;
  a personal or agent note is private and not counted. The page
  shows it instead of `items_delivered`, which counts only `delivered` rows first seen in
  the window and can read 0 beside conversations an item reached.
- Each node carries `comparable` (at least 10 conversations on each side, session
  analysis's `MIN_RATE_COUNT`); the page shows rates only for comparable nodes and counts
  otherwise.
- A comparable node whose with-item rate is at least 15 points below the without-item rate
  (session analysis's Needs attention gap) carries `worse_with_items`, its open or acted-on
  Topic Findings (while session analysis is on) and up to five organisation
  items that reached it. On a Category or Theme the gap must also hold inside its Topics
  (each Topic's gap, weighted by its conversations an item reached), so a node is not flagged
  only because items reach its harder Topics more often. Flags are computed on every read
  against the active taxonomy run and never stored: after a cold refit that replaces node ids
  they follow the new nodes, and earlier flags are gone. The page lists those nodes in one
  warning with the same caveat.
- A decision counts as a reviewer's only when its `policy_decision` is `review`. Pipeline
  judgement rows carry `approved_auto` and `rejected_auto`, impact carries
  `proposals_applied_auto` and `proposals_rejected_auto`, and the page shows reviewer and
  automatic decisions apart. Automatic decisions are those the approval policy applied
  (`auto`), proposals closed as already known or after their evidence was withdrawn.

### Memory use report

Impact says whether a conversation an item reached went well; it cannot say whether the item was
used, or whether an item that applied never arrived. With the `memory_use_report` switch on
(`corporate_memory_v2.use_report`, off by default), `GET /api/memory/use-report?days=30`
(`agnes admin memory use-report [--days N] [--json]`, admin only) counts that per active
organisation item, over the window's conversations that session analysis analysed and that sit
on a taxonomy path, the same set impact counts:

- **Loaded** is a `delivered` row in `memory_item_usage`. Chat writes the session's core set when
  the session starts; the analyst corpus writes it from the upload manifest.
- **Cited** is a memory claim naming the item in an assistant answer's `sources` block in a chat
  that also has a usage row for it. **Searched** is a `retrieved` row in a chat that never cited
  it. Both write `retrieved`, so the split comes from `chat_messages`: the report reads only the
  `sources` block of assistant messages in chats that have a usage row, in chunks of 500 chats
  under a 15 second statement timeout, and returns only the ids of organisation items the reader
  may see. Only the first `sources` block of each message is read, so an answer that cites an item
  in a second block undercounts **cited** (and counts that chat as **searched** instead); answers
  carry one block, so this is rare. The analyst corpus reports `retrieved_unsplit` and
  `kind_separable: false`.
- **Context cost** is `delivery.token_estimate` × the conversations an item was loaded into,
  beside the organisation share of the memory rules budget.
- **Candidate misses** are conversations whose user the item could reach (`select_items` for that
  user), where it was neither loaded nor cited, and either sit in a Conversation Topic where it was
  cited in another conversation (`same_topic`) or have a facet task summary naming one of its
  entities or a title word of six letters or more (`entity_terms`). They are candidates, labelled so,
  with no claimed precision. A model judge that confirms them is a separate, budget-gated step.

Rates are `null` under 10 conversations. An admin without transcript access gets the loaded and
retrieved counts and `null` for searched, cited and candidates, and the `sources` scan does not
run for them. The response holds counts and item titles only.

#### Memory use judge

The report cannot tell an item the answer followed without citing it from one it ignored, and it
cannot confirm a candidate miss. With the `memory_use_judge` switch on
(`corporate_memory_v2.use_judge`, off by default), a super admin prices a judge run with
`agnes admin memory use-judge --max-usd N [--days N]` and starts it by adding `--confirm`
(`POST /api/memory/use-report/judge`). The `memory-use-judge` job (`src/corporate_memory/use_judge.py`)
takes the same evidence as the report, and for every chat conversation with an item that was
loaded but not cited, or a candidate miss, makes one call (up to 12 items each) on the session
analysis model (`session_analysis.model`, as facet extraction uses it), resolved through the normal
routed extractor under purpose `memory_use_judge`, so an instance's own model and routes apply. Each call carries the facet task summary, the conversation's
last assistant answer without its `sources` block, capped at 16,000 characters, and the item
titles and statements; never a full transcript, and never a private conversation, which the
conversation set already leaves out. While session sensitivity is on, the conversation set holds
only chats decided `normal`, and a chat is judged only while its whole content is checked, so an
answer written after its last rating is never sent. For each item the model answers `applies` and `used`.

Each call is one attempt on one model: no truncation or rate-limit retries, and a route's cascade or
fallback model is refused before it is called, so a truncated, refused or failed answer counts in
`calls_failed`. A call's ceiling is priced with `src/llm_pricing.py` on the resolved model: input
counted as one token per UTF-8 byte of everything sent plus 1,000 tokens of framing, which no
tokenizer exceeds, and the full output allowance. Before each call the run stops if what it has
spent so far plus that ceiling would pass `max_usd`. After each call the call's actual cost, priced
from the usage the model reported, replaces its ceiling in what was spent; a call that reported no
usage, or zero input and output tokens, keeps its ceiling and is counted in
`calls_priced_by_estimate`. Ceiling and actual cost are priced the same way the LLM runtime records
its calls, so a model the price table does not know is priced from external rates on both sides. The dry run's
`estimated_usd_ceiling` is the sum of the ceilings. The calls land in `llm_calls` under purpose
`memory_use_judge`. The run writes
nothing to memory. Its job result keeps per-item counts only (`agnes admin memory use-judge-result
JOB_ID`, `GET /api/memory/use-report/judge/{job_id}`): loaded and judged, applied, used; candidates
judged and confirmed misses; unanswered. A run happens only when someone with authority for that
instance agrees to the exact command and cap.

## Brain pages

Behind the `brain_pages` rollout switch (off by default; Postgres-only; also needs
`corporate_memory_v2`, `artifact_knowledge_spaces`, `artifact_space_reader` and
`artifact_viewer`; with any of them off, Brain pages act as off), company memory is
written up for people in Artifacts by the system identity `brain@system.local`
("Agnes Brain"). Memory Items stay the truth; the pages are a human surface.
Design: `docs/superpowers/specs/2026-11-25-brain-pages-written-for-people-design.md`.
Code: `src/brain_pages/`, `app/api/brain_pages.py`.

Terms: a **Brain** is where a Brain Page lives and who may read it: **Company** (what
reaches everyone) or a **domain Brain** (a memory domain that has group grants and no
everyone grant; a domain shared with everyone feeds Company). The **Brain key** is
`everyone` or `domain:<memory domain id>`. A **Brain Space** is the Space of one Brain; a
**Brain Page** is one artifact about one subject; a **source note** is the margin marker
beside a sentence that opens a card with the memory behind it.

### Spaces and pages

- One Brain Space per Brain, titled `Brain · Company` or `Brain · <domain name>`; there are
  no combined group Spaces. Its home is the automatic index of `artifact_space_reader`:
  Agnes Brain writes the complete ordered member list and the groups through the same
  service as `PUT /api/artifacts/{id}/space-curation`. The groups are memory domains where
  one fits, otherwise a business function (Finance, Sales, Marketing, Operations, Customer
  care, Product, Data and reporting, People), and `General` only for what fits none of them
  (`brain_areas` rows are only that list).
- An item is placed with `brains_of`: an item that reaches everyone goes to Company;
  otherwise it goes to each of its domains that is a Brain, when its scope is `all` or its
  group scope equals that domain's grant groups. An item in two domains appears on a page
  in both Brains: the memory item stays the one truth, and a correction on either page
  fixes the item and both pages. An item with no domain and a group scope, an admins-only
  item or a narrowed one stays out and remains on Review and Learned.
- One Brain Page per subject, a Markdown artifact, from at least 3 active items of that
  Brain; a topic with fewer items keeps its own page when one item is a procedure (at least
  3 numbered or bulleted steps, or at least 600 characters). The assignment aims for
  subjects of about 5 to 20 items, titled in plain business words a colleague would search
  for (never table or schema names), and splits a broader one. A topic covers exactly one
  subject: the assignment never files a fact under a topic about another subject to fill
  it, never builds a catch-all ("Other", "General guidelines"), starts a new topic for a
  fact no listed topic covers, sees each listed topic's item titles and splits a topic
  whose items cover unrelated subjects. Nothing is folded. A subject below 3 items shows
  on the Brain's **General**
  page (topic slug `~general` in area `general`), which is published with any number of
  items; its assignment row keeps the subject (`section_key` = `area/topic`), so the
  subject gets its own page as soon as it has 3 and the General page is trashed when
  it has none. The writer gets each fact's subject title and gives every subject its
  own section; the subjects are part of the page fingerprint, so renaming a small
  subject rewrites the General page. A sync asks the model to regroup the whole
  structure when the stored placement format (`brain_page_state` key `placement:format`)
  is older than `PLACEMENT_FORMAT` in `src/brain_pages/sync.py`, and on a full sync
  (`agnes admin jobs enqueue brain-pages-sync` with `{"full": true}`). A regroup first
  asks, per topic of at least 3 facts, which facts are about another subject than its
  title (`off_subject`); those facts are filed again in the same run (`refiled` in the
  sync result), and the regroup call may then split, rename or merge topics. The format is
  stored only when every model call of the run worked, so a failed regroup is retried.
  Topics placed before one-subject placement (the lone-fact rule and folding) are cleaned
  this way once after the upgrade. A domain Brain's page title ends with ` · <domain name>`; Company pages have
  no suffix. There are no links between pages of different Brains.
- A page never shows more than a session would receive: items gated per person (SharePoint
  readability) stay off shared pages and are counted as `off_pages` in the `brain-pages-sync`
  result. When a page's Brain no longer holds its items, or it has no items left, the page
  is trashed in the same sync, before any rewrite can fail.
- Brain pages have origin `brain`, set by the server only. They are left out of the
  ordinary artifact list and search; `GET /api/artifacts?origin=brain` lists those the
  caller may read (empty while `brain_pages` is off). While `brain_pages` is on, the Brain
  rail item opens `/artifacts?origin=brain` (`can.brain_pages`); off, it opens
  `/knowledge`. Global search shows a "Brain" group. Brain pages get no preview pictures.
- Access is live from the Brain, with no copied shares: Company is readable by any
  signed-in person (not service accounts or system identities, as for everyone-shared
  artifacts); a domain Brain by the people who receive that memory domain (admins read
  only). Agents read with the caller's rights within the agent's memory-domain scope
  (Company: an agent whose people behind it are all persons); only Agnes Brain publishes.
  Any change to a domain's grants or sharing closes that Brain's pages and Space, and the
  Company pages whose current version shows a fact of that domain, and bumps their share
  generation in the same request; the sync it queues reopens them with content for the new
  reach (a sync already running leaves pages closed after it started for the next run,
  and every close restamps the time, so a second change closes them again). A review
  decision that changes an item's reach closes the pages whose current version shows that
  item the same way. Earlier versions are readable by a reader only while every fact on
  them is still active and still in that Brain (or replaced by an active successor that
  is); a version with no recorded facts, like every other case, is for Domain Owners of the
  domain and admins only. The rule holds on every route
  that serves a version: versions, content and page reads, source notes, embed codes and
  the reader host. Code: `src/brain_pages/access.py`.
- Excerpts from sessions marked sensitive or private never reach a page.

### Under Brain autopilot

With `brain_autopilot` on, read on every call:

- **One Brain Space for the whole company.** `brains_for` puts every active
  item with scope `all` in Company, whatever its domains and their grants; an
  item with a group, person or agent scope, or from a restricted source
  (`private_source_at`, SharePoint readability), stays off pages. Domain Brains
  get no new items, so their pages are trashed on the next sync. Domains stay
  stored and are only a hint for the grouping; turning the switch off brings
  the domain Brains back.
- **Areas by business function.** One subject per page holds on every instance;
  under autopilot the assignment (`assign_system(by_function=True)`) treats
  memory domains only as a hint and groups topics by business function.
- **A conflict on a page.** A disputed item's own view is attributed to the
  people who taught it (`load.with_own_views`), so the sentence reads "Petr says
  …; Jana says …". The page record keeps the disputed item ids (`disputed`).
  After each sync publishes, `conflicts.py` posts one comment per open conflict
  proposal, as Agnes Brain, on the first body sentence of a Company page whose
  current version shows that item as disputed. The comment @mentions the card's
  parties who may read the thread (up to 20), lists each side's statement with
  the names behind it and links the decision card (`/settle/item/<id>`). The
  thread is kept in `brain_conflict_comments` (one row per proposal). Agnes's
  own comment is not a page signal.
- **When it settles.** Once the proposal is no longer open and the page's
  current version no longer marks the item as disputed (or after 24 hours),
  Agnes replies in the thread with the statement that now stands ("Settled: …
  The page now says so.") and marks the thread addressed. Settling a card
  queues the sync, so this happens within one run. The sync result counts
  `conflict_comments_posted`, `conflict_comments_replied` and
  `conflict_comments_waiting`.

### How a page is written

- `write.py` gives the model the subject, the items (with disputed flags and their
  conflicting item) and the links Agnes found (catalog tables, data sources, skills,
  artifacts; only resolved names may be linked). It returns structured sentences, each
  naming at least one item id; a sentence naming none or an unknown id is dropped. The page is
  written in the language most of its items use; dates that are part of a fact stay, but never
  when or by whom an item was taught. The model never writes markup: the renderer
  writes Markdown only (`# Title`, `**In short:** …`, `## heading`, paragraphs), with no
  custom CSS, and publishes `{"markdown": md}`. Where people disagree, the page says who
  said what. Bare URLs in page text are not links; only resolved entities are.
- Links: tables, data sources and skills link to their app page; an artifact links only when
  everyone who reads the page may read it (shared with everyone, or with every group of the
  reach), so a private artifact is never linked. Every link opens the app URL.
- `check.py` checks every sentence, the title and "In short" against the items behind them,
  and reports facts left out and disagreements blended. A sentence the items do not back is
  replaced by its first item's statement (a rejected title is replaced in the heading and the
  artifact title alike). When the first draft leaves an item uncited, or the check reports a
  fact left out or a blended disagreement, the writer gets one repair round: the same items
  plus the exact problems (the missing items with their statements, the blended sentence and
  the disputed items), then the check runs again. The repair is part of the same page's
  rewrite (it does not count again toward the 25 a run) and is counted as `repaired` in the
  sync result. A page that still fails is published as the fallback, never
  half-checked: one section with a paragraph per item, a disputed item attributed ("Some say …;
  X says …"). When the check itself errors on a page whose published version is prose, that
  version stays and the page is retried on the next run (`check_errors` in the sync result).
- Models: purposes `brain_pages_write` and `brain_pages_check` (workload `corporate_memory`)
  run on the live setting `corporate_memory_v2.brain_pages_model`, read on every call; blank
  uses the instance's `standard` tier model. The audit uses the `heavy` tier (Opus) and the
  comment classifier the background memory model.
- A page is rewritten only when the fingerprint of its items, links or open audit
  findings changes, or when `PAGE_FORMAT` changes (a format change rewrites every page, at
  most 25 a run, the rest on the next runs). Spend is logged per purpose.

### Source notes and the card route

Each sentence has an opaque id (`bs_` plus 16 hex characters). The Brain, not the artifact
properties, stores the provenance: `brain_page_state.sentences` keeps, per published
revision and per sentence, its `text`, its `item_ids` and its `section` (index of the
section; `-1` for In short), with `items` mapping to the item revision, so a comment on an
older revision still maps to its items. In the viewer (`brain_page: true` on the artifact
detail) the page fetches `GET /api/brain-pages/pages/{artifact_id}/sentences?revision=n`
(`{sentences: [{id, text}]}` in page order, same access as the page), sends them to the
reading frame, which finds each sentence's text in the rendered Markdown, and the viewer
draws a margin dot per sentence, in a margin the frame keeps on the page's content column
(`main`, `article` or the body) so no dot covers text. The card comes from
`GET /api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}` (optional `?revision=`):
`{sources: [{who, when, their_words, conversation_url}], review_url}`. It is checked at click
time: only sources from items the caller receives; `their_words` is `null` unless the caller
curates the item's domain or is an admin (other readers see who and when), and always `null`
for a source without words (a fact added from a Memory Note), which still shows who and when,
once per item and person; `conversation_url`
only for the session owner or an admin who may read transcripts; `review_url` only for
Domain Owners of the item's domains and admins; `404` when the caller may not read the page. The
page itself holds no item id, name or date. Opening a card is audited as
`memory.evidence_opened`.

### Comments

A comment on a Brain Space or Brain Page calls `on_comment` (`comments.py`) from the artifact
comment hook. Only people's comments count; the Brain's own replies never do. People never
pick a type: the `brain-pages-settle` job runs every new comment through one classifier
(`classify.py`, purpose `brain_pages_comment`) with the comment, the quoted sentence (mapped
by the thread's own selector and version to the sentence ids of that revision, then to items)
and the page's items. Agnes decides:

- `correction`: an `item_report` signal for each named item (`user_corrected`, confirmed by the
  user, `capture_id="artcomment:<thread_id>:<item_id>"`), and direct improvement is queued so
  it skips the hourly wait. One comment can correct several items, with one link row each.
- `new_knowledge`: an `explicit_capture` signal.
- `structure`: a request passed to the next arrangement of that reach; no memory signal.
- `none`: no signal and no reply.

Limit: the same per-day cap as item reports (`REPORTS_PER_DAY`), counted for page comments
apart from chat; over the cap Agnes replies in the thread that it did not record the comment.
Trust: page comments never get owner or auto trust, and `artifact_comment` is in
`NON_SHAREPOINT_SOURCES`.

**Suggest text** on a selected sentence opens a comment starting with `Suggested text: `; it
is an ordinary comment and goes through the same classifier.

### Settle replies

`settle.py` (job `brain-pages-settle`) first classifies pending comments, then watches each
linked comment's signal and proposal. When the proposal is decided and the page has been
republished, Agnes replies once in the thread (what changed and what did not) and sets the
thread to `addressed` with `addressed_in_version`, or `dismissed` with a note. It waits for a
sync that ran after the decision, queues one if none did, and gives up after 24 hours with a
plain reply. A change that is not on a page (reach too narrow) gets a reply saying so; on a
Brain Space the reply is the plain "a reviewer applied this change". A reply that covers
several items names an item only when every reader of the page receives it; any other item
gets a line without its title. A structure request gets its thank-you only after a sync
arranged it. A comment whose classification keeps failing is retried in turn with the others
and closed with the plain reply after 24 hours, so it never blocks newer comments.

### Domain Owner panel

With `approval_policy: review`, a pending proposal is not page content. A person who may
decide it (a Domain Owner of every domain it names, or an admin) sees a **Suggested
changes** panel in the side panel of the Brain Page, keyed by the page artifact: current
text, suggested text, its checks and the confirmed decisions, with Accept and Reject, which
call the existing `review.decide()`. Read endpoint:
`GET /api/brain-pages/pages/{artifact_id}/suggestions` (`404` while off; empty for a Brain
Space). It lists the open proposals for the page's items and, found through the comment's
signal, a new statement suggested by a comment on the page when its reach is the page's.
Proposals that do not fit one item stay on the Review page. The viewer payload carries
`viewer.is_brain`. A Brain Space shows no count. Under `auto`, the change applies after the
checks, as today.

### Audit on demand

`brain-pages-audit` is not scheduled; an admin runs it with
`agnes admin jobs enqueue brain-pages-audit` (payload `{"limit": n}`, default 20). It re-reads
a sample of published pages, least recently audited first and never fallback pages, against
the items at the revisions each page was written from, with the instance's Opus model
(purpose `brain_pages_audit`). It stores findings (unsupported sentences, dropped facts,
blended disagreements, repeated facts) and per run the counts and the error rate. A page with
findings is rewritten by the next sync with the findings given to the writer as problems to fix.

### Jobs

| Job | Schedule | Payload |
|---|---|---|
| `brain-pages-sync` | every 5 minutes | none; `{"full": true}` rewrites every page; `{"reset": true}` trashes every artifact Agnes Brain owns and forgets all Brain state except the audit run history; `{"revert_restructure": "<id>"}` reverts one restructure |
| `brain-pages-settle` | every 2 minutes | none |
| `brain-pages-audit` | on demand only (not scheduled) | none; `{"limit": n}` |

Reset (`agnes admin jobs enqueue brain-pages-sync --payload '{"reset": true}'`) trashes, not
purges, so earlier pages stay in the trash; if any artifact cannot be trashed, Brain state is
kept and the next reset retries. The audit run history (`brain_audit_runs`) survives a reset;
page-level audit rows go with their pages. Run a normal `brain-pages-sync` and then
`brain-pages-settle` after it.

**Upgrading from the earlier Brain pages build.** An instance that ran the earlier build (one
Brain Space per area with sub-pages) must run the reset payload once after upgrading: the new
build does not clean up the old area artifacts by itself.

The sync and settle jobs are enqueued by the scheduler only while `brain_pages` is on, Postgres is in
use and memory is configured. The sync holds an advisory lock, so two never run at once. A
sync is also queued (best effort, one queued run at a time) when a memory domain's sharing
changes (`set_shares`, `POST`/`DELETE /api/admin/grants`) and when an applied proposal
changes an item's scope or domains, so pages follow access changes without waiting for the
schedule.

### Who writes and reads Brain artifacts

Only the Agnes Brain identity changes the content of an artifact it owns: every other actor,
Admins included, gets `403 brain_page_read_only` from the shared edit gate
(`ArtifactContentAccess.require_edit`), which covers new versions, page creation, page
publishes, moves and trash. Agents and other restricted principals never reach Brain
artifacts, but an agent may read one with the caller's rights: Company for any agent with a
person behind it, a domain Brain when the domain is inside the agent's memory-domain scope
(`brain_read` in `src/brain_pages/access.py`). Agents never edit them.

### The switch

`brain_pages` (features.brain_pages, live). Off: nothing is published, synced or shown, and
every artifact with origin `brain` is unreadable (`404`) on the app and the reader host
for everyone, Admins included (`brain_page_off` in `app/artifacts/access.py`), so pages never
stay readable with access changes that no longer reach them. Turning the switch on again shows
them, and the next sync brings them up to date. `knowledge_search` hits for organization items
carry `page_url` when a page shows the item.

## Enabling corporate memory on an instance

Enabling an instance is an admin action on that instance: settings in `/admin/server-config` (or `agnes admin config`), plus the operator steps named below. No Terraform, Secret Manager entry or fleet `tfvars` change is involved. Run it on the development instance first, then on the pilot.

### Before you start

1. **The image carries M6**, meaning PR 4 is merged and the instance's release channel has a build after it. Check `/admin/server-config`: the `corporate_memory_v2` section lists `recheck_interval_days`.
2. **The app-state backend is Postgres.** On DuckDB every memory route answers `501 requires_postgres_backend` and nothing runs.
3. **The image is the `-rich` one** (the `agnes[embeddings]` extra) if you want topic comparison on *Impact* and embedding retrieval for the improvement agent. Without it, memory works with the lexical fallback, *Loop health* says so, and *Impact* compares with all chat conversations.
4. **An LLM is configured** for structured extraction (the instance's `ai` settings), and the chat provider works, because memory checks run as real chat turns.
5. **Estimate the backfill.** Turning memory on re-extracts the corpus once at the current signals prompt version, 5 (spec §5.1). Open `/admin/session-analysis` and read the backfill estimate (#2541) for the selected version before turning the switch on.

### Settings to turn on

| Setting (`instance.yaml` path) | Switch name | Value | Why |
|---|---|---|---|
| `session_analysis.enabled` | `session_analysis` | `true` | Memory needs session analysis (spec §8.2). |
| `session_analysis.model` | — | a small structured-extraction model id | One call per conversation; blank means the instance's frontier model. |
| `session_analysis.clustering.enabled` | `session_analysis_clustering` | `true` | Topics for *Impact*'s same-topic comparison. |
| `corporate_memory_v2.enabled` | `corporate_memory_v2` | `true` | The rebuilt memory: signals, proposals, checks, delivery, re-checks. |
| `corporate_memory_v2.approval_policy` | — | `review` | Every proposal waits for a person during the pilot (spec row 2). |
| `corporate_memory_v2.min_distinct_users` | — | `2` | Only matters under `auto`. |
| `corporate_memory_v2.auto_audience_hints` | — | `[org-wide]` | Only matters under `auto`; add `team` to apply team-hinted knowledge. |
| `corporate_memory_v2.knowledge_groups` | — | `[]` | A proposal from someone in exactly one listed group is scoped to it; several waits for a person; none stays `all` and is flagged to admins. |
| `corporate_memory_v2.check_daily_budget_usd` | — | `5` | Spec row 26. |
| `corporate_memory_v2.check_runs_per_arm` | — | `3` | Spec row 26. |
| `corporate_memory_v2.check_margin` | — | `0.5` | Spec row 26. |
| `corporate_memory_v2.recheck_interval_days` | — | `14` | M6 default. |
| `corporate_memory_v2.stale_after_days` | — | `90` | M6 default; a two-week pilot never reaches it. |
| `corporate_memory_v2.trust_upstream_approval` | `memory_trust_upstream_approval` | `false` | Kai's approval does not count as review by default (spec row 9). |
| `corporate_memory_v2.settle_unproven` | `memory_settle_unproven` | `false` | Rollout: settles no-gain proposals under `auto` only. |
| `semantic_layer.annotations_enabled` | `semantic_annotations` | `true` | Source-gap proposals can be applied as semantic annotations (spec §5.10). |

### Operator steps after the settings

1. **Nothing to restart.** The settings are live: every request and every job reads them on each call, and the scheduler re-derives its job list every minute (`RECONCILE_INTERVAL_SECONDS`), so a row whose feature you just turned on is added within a minute. That covers `session-facets` (session analysis), `corporate-memory-improve` (hourly), `corporate-memory-check` (every 10 minutes) and `corporate-memory-recheck` (hourly).

   **Verify they started:** open `/admin/improvement/health` → *Runs*, or run `agnes admin memory pipeline --json`. Within an hour `session-facets` has a recent run, and within 10 minutes `corporate-memory-check` does. "Run now" on `/admin/session-analysis` starts a session-analysis pass straight away.
2. **Create memory domains** in `/admin/corporate-memory`. A memory check runs only on everyone-addressed proposals and sees everyone's domains plus the proposal's own (spec rows 21 and 32), so a domain shared only with a staff group is checked too. Share the group domains with their groups.
3. **Name curators** in `/admin/access`: grant `memory_domain_curation` on a domain to the people who review it.
4. **Kai notes** (instances with a Keboola connection only). In `/admin/semantic-layer`, make sure a Keboola Metastore semantic source with a `connection_id` is enabled. Its sweep imports approved Kai notes (M5b). Without one, the source is absent, not failing.
5. **Tell the pilot users where to look:** `/memory/items` for what they receive, and **Suggest for everyone** in chat.

### Checks after enabling (record the results on #3837)

| When | Check | Where |
|---|---|---|
| +1 hour | Signals are arriving: counts by kind are rising. | `agnes admin memory signals list`, *Loop health* → Signals |
| +1 day | The re-extraction finished, and its cost is what the estimate said. | `/admin/session-analysis`, *Loop health* → Cost |
| +1 day | Proposals reach *Review*, memory checks run, and today's check spend stays under the budget. | *Review*, *Loop health* |
| +2 days | An approved item reaches a chat. Ask a question it answers, then look at the item's *Usage*. | *Memory items* → item → Usage |
| +7 days | Reviewer judgement per signal kind looks sane, with no kind mostly rejected. | *Loop health* → Reviewer judgement |
| +14 days on the pilot | **Criterion 7:** *Impact* shows proposals created, share approved, share verified, items delivered, and conversations attributed with their success rate against the same topics. Paste a screenshot and the `agnes admin memory impact --days 14 --json` output on #3837, and close TEAG-283. | *Impact* |

### Moving from development to pilot

Move on when the development instance has run at least 7 days with:
- no failed `corporate-memory-*` job left unexplained;
- check spend under budget every day;
- at least one item delivered and used.

Then apply the same settings to the pilot `<instance>`. Domains and curators there are the pilot owner's call.

### Turning it off

Set `corporate_memory_v2.enabled: false`. Nothing is delivered, and checks, re-checks and signal capture stop. Items, proposals and signals are kept. Session analysis returns to its version 1 prompt and re-extracts nothing (spec §5.1). There is no legacy store to fall back to (spec row 35).
