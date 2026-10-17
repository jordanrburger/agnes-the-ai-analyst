# Team conversations with a shared agent (Chat Channels) — design

Status: draft for Petr's review, 2026-10-17. Phase 4 of the agent conversations
work (phase 1: Agent Conversations and phase 2: Agent Topics, both on `main`;
phase 3: Standing Instructions, PR #4733, open). It replaces the amendment
proposal of the same day and folds in Jordan's review of it (PR #4738 comment,
accepted by Petr). Everything is built behind a switch, default off, so the
team can try it on dev and then decide the way forward.

It takes the access model of Jordan's approved
[`2026-10-14-chat-channels-design.md`](2026-10-14-chat-channels-design.md)
whole: R1 and R2 unchanged, R3 as a dependency on the memory work, R4 (Slack)
out of scope. §13 lists every difference and why.

## In plain words

Petr's model has three kinds of agents: a **personal** agent, a **shared
colleague** of a team, and an agent **hired from a catalogue** (planned
separately). This document is the shared colleague.

A team gets one conversation space with one agent in it: a **Chat Channel**.
Inside it the team keeps several lasting **threads**, one per matter ("Q4
pricing", "Weekly numbers"). Every member reads every thread, people talk to
each other freely, and the agent answers only when someone @mentions it.

The agent in a channel uses only data that **every member** may read. The
channel declares that data up front (its **Channel Scope**); nobody can be
added who lacks it, and the agent's access is recomputed from the live grants
of all members on every request. Data that differs per person (row-level
policies, per-document SharePoint access, a person's own credentials, personal
memory) is never used in a channel; the agent offers **Ask privately** instead.

The team gives the agent lasting instructions the same way a person does
("from now on report in EUR"). Owners and managers change them directly; when
another member asks for one, it becomes a proposal in the channel that an owner
or manager accepts with one click. Every change is recorded with who made it
and can be undone. In a channel these replace everyone's personal
instructions.

A manager can set up a **Scheduled Channel Post**: the agent runs on a schedule
and posts into one chosen thread, under the team's shared access, never one
member's.

In the navigation the channel appears under its agent in the **Agents**
section, next to the person's own private conversation and topics with that
agent, with its own unread mark. Private conversations are never merged into a
channel, and sharing an agent keeps meaning "you may run it privately".

## 1. Decisions taken (Petr, final)

| # | Decision |
|---|---|
| D1 | Three kinds of agents; this is the shared colleague: **one agent per channel**, several people, several threads per channel. |
| D2 | The agent answers **only when @mentioned**. |
| D3 | Team standing instructions replace personal instructions in channel runs. **Revised 2026-10-17 after Jordan's review:** owners and managers edit directly (including `/remember`); a member's `/remember` or a capture from a member's message becomes a proposal an owner or manager accepts with one click. Every change audited with its actor and undoable. No lock. |
| D4 | The agent may post on its own (scheduled) into a **configured thread**, under the channel's intersected access, never one member's. |
| D5 | Members are individuals. A group can be added at once as a **snapshot** (no live sync). Someone lacking the Channel Scope cannot be added. |
| D6 | Agent-centric UX: the channel shows under its agent in the Agents section, with unread per member, next to the private conversation and topics. Never merged. Agent sharing keeps meaning "may run privately". |
| D7 | One switch, default off; Postgres only. The team tries it on dev, then decides the way forward. |

## 2. Glossary decision

**Keep "Chat Channel"** (GLOSSARY.md → *Chat*, already entered as _not built
yet_). "Team conversation" is the plain-words description, not a term: "team"
collides with groups (`user_groups`) and would suggest a team is an account.
The UI section under an agent is labelled **Channels**, where the chat context
makes it unambiguous, as Jordan's spec already allows.

Glossary changes in PR 1:

| Term | Change |
|---|---|
| **Chat Channel** | Amend: one agent per channel; lasting threads; drop "the agents added to it". |
| **Channel Scope** | Unchanged. |
| **Channel Thread** _(new)_ | One lasting conversation inside a Chat Channel, with a title, its own history and an unread mark per member; closed when its matter is done, reopenable. _Avoid_: topic (an Agent Topic is private), room, sub-channel. |
| **Thread Footprint** _(new)_ | The data items the agent's turns in one Channel Thread actually read. A member sees the thread only if they hold all of them. |
| **Ask Privately** _(new)_ | Continuing a channel question in a private Agent Topic with the same agent, under the asker's own access. |
| **Scheduled Channel Post** _(new)_ | An agent run a channel manager sets up to post into one Channel Thread on a schedule, under the channel's shared access. _Avoid_: report (collides with Report action), broadcast, digest. |
| **Standing Instruction** | Amend: a Chat Channel keeps its own list for its agent, changed by its owners and managers (other members propose) and used instead of personal ones in that channel. No new term. |

## 3. Data model (Postgres only)

New tables in Alembic revisions only, SQLAlchemy models in `src/db_pg.py`, one
PG-only repository `src/repositories/chat_channels_pg.py` registered with the
PG backend only. On DuckDB app-state every route answers the typed
`501 requires_postgres_backend`.

| Table | Key | Columns |
|---|---|---|
| `chat_channels` | `id` | `name, description, agent_id (FK agents, immutable), created_by_user_id, archived_at, created_at, updated_at` |
| `chat_channel_members` | `(channel_id, user_id)` | `role (owner, manager, member), added_by_user_id, added_via_group_id (nullable, audit only), joined_at, left_at` |
| `chat_channel_scope_items` | `(channel_id, resource_type, resource_id)` | `added_by_user_id, added_at` |
| `chat_channel_threads` | `id` | `channel_id, title, started_by_user_id, message_seq bigint, footprint jsonb, closed_at, closed_by_user_id, created_at, last_message_at` |
| `chat_channel_messages` | `id`; unique `(thread_id, seq)` | `channel_id, thread_id, seq, author_kind (person, agent, system), author_user_id, asked_by_user_id, turn_id, body, mentions_agent bool, shared_from_private bool, created_at` |
| `chat_channel_thread_reads` | `(thread_id, user_id)` | `last_read_message_id, updated_at` |
| `chat_channel_instruction_proposals` | `id` | `channel_id, action (add, update, remove), instruction_id (nullable), text, proposed_by_user_id, source (chat, remember, web, cli), source_message_id, status (pending, accepted, declined, superseded), decided_by_user_id, revision_id, decided_at, created_at` |
| `chat_channel_turns` | `id`; partial unique `(thread_id) WHERE status = 'running'` | `thread_id, message_id, kind (mention, scheduled_post), asker_user_id, scheduled_post_id, status (queued, running, done, failed, cancelled, refused), refusal_code, created_at, started_at, ended_at` |
| `chat_channel_scheduled_posts` | `id`; unique `(channel_id, name)` | `thread_id, name, schedule, prompt, enabled, configured_by_user_id, paused_reason, last_run_at, last_status, last_run_id` |
| `chat_channel_post_receipts` | `producer_key` | `producer_id, thread_id, fingerprint, message_id, seq, response, created_at` (same shape as `agent_thread_post_receipts`) |

Other changes:

- `chat_sessions` gains `channel_thread_id` (nullable, unique where not null).
  `Surface` gains `CHANNEL`. Session Origin gains `channel`, in the refused set.
- `agents` gains `allow_in_channels boolean default false`.
- `standing_instructions` gains `owner_kind (person, chat_channel)` and
  `chat_channel_id`; `person_user_id` becomes nullable; a check constraint
  requires exactly one owner. `standing_instruction_revisions` gains
  `undone_by_user_id`. (§6)
- No `users` row, account or token is ever created for a channel.

### 3.1 Agent seats and `agent_thread` rows

- Each Channel Thread has **one seat**: an ordinary `chat_sessions` row with
  `agent_thread = 'channel'`, `channel_thread_id` set, `agent_id` = the
  channel's agent, surface `channel`, origin `channel`. Created on the first
  agent turn in the thread.
- `agent_thread = 'channel'` reuses phase 1's segment renewal
  (`thread_segment_started_at`, token base) so a long-lived thread renews its
  sandbox between turns while the transcript carries on. It never uses
  `thread_agent_post_seq`/`thread_read_seq`; per-member read state lives in
  `chat_channel_thread_reads`.
- **`user_email` of a seat** holds a reserved marker, `channel:<channel_id>`,
  that matches no account (fail closed, unlike Jordan's creator placeholder):
  per-person queries never match a seat, so seats stay out of `/chats`, the
  rail, run lists and session analysis, and an unswept reader finds no person
  and refuses instead of acting as the creator.
- **The `user_email` sweep** (Jordan §7.1) still runs in PR 1: every reader of
  `chat_sessions.user_email` is classified channel-aware (principal resolver,
  broker token mint, standing-instructions resolver, memory delivery, cost
  attribution) or channel-excluded, and the channel-aware ones branch on
  `channel_thread_id` first.
- `chat_channel_messages` is the source of truth that members read. The seat's
  `chat_messages` are the engine's view. Before each turn the seat receives
  every thread message since its last turn, labelled by speaker ("Ana:").

### 3.2 Per-member read state

- `chat_channel_threads.message_seq` advances by one for every stored message
  (person, agent, system), in the same transaction, under a row lock.
- `last_read_message_id` points at the last message the member has seen;
  order is the message's `seq`. Unread for a member = the thread has a message
  with a higher seq than their last read one. Posting a message moves the
  author's mark to it. Opening a thread moves the mark to the last message
  shown, never backwards (as phase 1's `mark_read`).
- **Unread follows Thread Footprint visibility.** A thread the member cannot
  open (§4.5) never counts as unread, in the thread list, the channel's rail
  dot or any count. The same visibility function decides both.
- A member who joins starts with the mark at the thread's last message: nothing
  old shows as unread. Built in PR 1.

## 4. Authority model

### 4.1 Channel Principal

Every seat request runs under a new `ChannelPrincipal`, rebuilt from the
database on every request (the token carries only the seat's session id):

```
effective = resolve_agent_authority(channel.agent)
          ∩ channel_scope(channel)
          ∩ ⋂ live grants of every current member
```

- Fields: `session_id, channel_id, thread_id, agent_id, member_user_ids,
  asker_user_id, asker_email, intersection`.
  `internal_tables_reachable = False`.
- Joins `PRINCIPAL_TYPES`. No admin short-circuit for the principal. Member
  grants come from `_allowed_ids_for_user`, as `compute_grant_intersection`
  does for co-sessions.
- The **asker** (the person whose message queued the turn, or the configurer of
  a Scheduled Channel Post) is recorded for accountability only: rate limits,
  spend and concurrency caps, `agent_runs` actor, cost attribution, audit. The
  asker widens nothing.
- The agent owner's personal scope, memory and credentials are never lent.
- **Default deny.** Each enforcement site opts in explicitly: query, catalog,
  broker, foundation MCP tools. Refused under a `ChannelPrincipal` in this
  design: artifact publishing, wallet and payments, sharing, delegation
  (`delegation_requires_single_driver`), `post_to_conversation`
  (`post_requires_single_driver`, unchanged), Passthrough. A sweep over
  `PRINCIPAL_TYPES` branches proves no site falls through to a single-user path.

### 4.2 Scope declaration and changes

- The creator declares the Channel Scope at creation: items they hold and the
  agent can reach. Eligible items: data packages, tables, metrics and knowledge
  collections governed by `resource_grants`. SharePoint collections under
  per-document access are not eligible.
- **Add an item:** owners and managers, only if every current member holds it
  and the agent can reach it; otherwise `422 scope_item_not_shared` (managers
  see whom it is missing for) or `422 scope_item_outside_agent`.
- **Remove an item:** owners and managers, always allowed. Threads that used it
  stay visible only to members who hold it (Thread Footprint).
- Scope changes post a system message into every open thread.

### 4.3 Join and leave

- **Add a person:** owners and managers. The person must exist, hold the CHAT
  grant and every scope item now; otherwise `422 member_lacks_scope` naming the
  missing items (`member_lacks_chat` for CHAT). `max_members` (50) caps the
  channel.
- **Add a group (D5):** expands the group's current members once. Qualifying
  people are added (`added_via_group_id` recorded); the response lists the
  refused ones with their missing items. No later sync.
- Members do **not** need an AGENT grant: membership is the permission to
  address the agent in this channel. Ask Privately needs it (§4.6).
- **Leave or removal:** access ends at once, including live streams. Past
  messages stay, attributed. The last owner cannot leave without naming
  another owner or archiving.
- **Seating the agent:** the creator must be able to run the agent and the
  agent's owner must have set `allow_in_channels`
  (`403 agent_not_allowed_in_channels`). The agent owner sees the channels
  their agent sits in and can withdraw it: `allow_in_channels = false` or
  deleting the agent makes every such channel read-only
  (`409 channel_agent_unavailable` on mention). Being in a channel never
  exposes anyone's private conversations.

### 4.4 Revocation

- A member losing a scope grant, or the agent's authority narrowing, drops the
  item from the effective scope on the next request (live intersection). All
  members see "an item of this channel's scope is unavailable; the agent can't
  use it"; owners and managers see who and which item.

### 4.5 Thread Footprint

- Recorded from the same per-request access check that authorised each read
  under the `ChannelPrincipal`, so it is exact, never inferred from text.
  Accumulates over the thread's life, including Scheduled Channel Posts.
- A member sees a thread (list entry, unread mark, messages, stream, Ask Privately seed)
  only if they hold every footprint item, checked live on every read. A hidden
  thread shows as a count: "1 thread uses data you can't read".
- Matters after revocation, scope removal and for late joiners; one function
  used by every read path.
- **Before an agent message is stored**, the turn's footprint is checked
  against every current member (membership may change during a turn). On
  failure the message is not stored, the turn ends `refused`
  (`footprint_not_shared`), and the thread shows a system note without
  content.

Invariant: nobody reads, in a channel, an answer built from data they could not
read themselves.

### 4.6 Per-person data and Ask Privately

Refused under a `ChannelPrincipal`, with a typed reason the agent can explain:

| Data | How it refuses |
|---|---|
| Tables with a row-level access policy | `PolicyIdentityUnresolvable` (`src/access_policy.py`), as for co-sessions |
| SharePoint collections under per-document access | not eligible scope items; a read through one refuses |
| Passthrough reads | Session Origin `channel` is refused (`assert_session_id_reads_as_person`) |
| A person's own MCP connections and OAuth credentials | not reachable |
| Personal memory, User Memory, personal notes in agent memory | never delivered (§8) |
| Personal Standing Instructions of any member, including the agent owner | never delivered (§6) |
| Wallet, payments, x402 | refused |
| Agent owner's personal scope and notes | never lent |

**Ask Privately**, offered on every agent answer and by the agent after a
per-person refusal:

- Only for a member who can run the agent privately (AGENT grant or owner);
  otherwise the button explains whom to ask.
- Opens a new private **Agent Topic** with the same agent titled
  "From <channel>: <thread>" (`thread_created_by = 'person'`), or the person's
  Agent Conversation when topics are off. Seeded with the thread's last
  messages the person can see (capped by `ask_privately_seed_chars`, 8000) as a
  quoted, labelled block, plus their own question. No LLM summary: the content
  is channel-safe and already readable by that person.
- Nothing flows back automatically. **Share to channel** posts text the person
  chooses as their own message, `shared_from_private = true`, labelled. The
  person is accountable for it.

### 4.7 Who can do what

| Action | Who |
|---|---|
| Create a channel | Anyone with CHAT, while the switch is on |
| Rename, describe, members, roles, scope, edit team instructions, accept or decline proposals, undo, Scheduled Channel Posts, archive | Owners and managers (roles: owners only) |
| Create, close, reopen a thread; post; @mention; propose a team instruction; Ask Privately | Any member |
| Delete a channel (hard erase) | Owners, and admins |
| Admin | List channels, archive or delete one, read a transcript through the existing audited admin transcript tools. Not a member by default; no reach inside turns. |

## 5. Turn-taking

- **Mention only (D2).** A turn is queued only by a message that mentions the
  channel's agent (`@<agent-slug>`, or the composer's "Ask <agent>" toggle,
  stored as `mentions_agent`). Other messages are people talking; they become
  context for the next turn.
- **One turn at a time per thread.** Turns run FIFO from `chat_channel_turns`.
  A mention while a turn runs is queued; `max_queued_turns` per thread (3)
  caps it with `429 channel_turn_queue_full`. Each queued mention is its own
  turn with its own asker; the later turn sees the earlier answer. Threads of
  one channel run independently.
- **No self-trigger.** An agent message, a system message or a Scheduled
  Channel Post never queues a turn, even if it contains the agent's mention.
  This is the bound Jordan's hand-off limit gave; with one agent there are no
  hand-offs.
- **Questions and approvals** the agent raises mid-turn go to the asker only;
  others see "waiting for Ben". **Stop** is allowed to the asker and managers.
- **Budgets.** A turn counts against the agent's `token_budget_monthly`
  (broker, `429 budget_exhausted`) and the asker's own spend cap, rate limit and
  concurrency cap. Cost rows carry the asker, the agent and `channel_id`.
- **Notification.** The asker gets a live notification when the answer lands
  (as `announce_post` does in phase 2); others get the unread mark only.

## 6. Team standing instructions

Built on PR #4733's store (open), not beside it.

- **Owner kind.** `standing_instructions` row with `owner_kind = 'chat_channel'`,
  `chat_channel_id`, `agent_id` = the channel's agent, `person_user_id` NULL.
  No fabricated team person.
- **Who edits directly.** Owners and managers, through the settings page, the
  API, the CLI, `/remember` in a thread, or capture from their own message in
  a mention turn. Each change is a revision whose `created_by_user_id` is that
  owner or manager.
- **Proposals from members.** A member's `/remember`, a capture from a
  member's message, or a member's add/edit/remove on any surface creates a
  `chat_channel_instruction_proposals` row instead. The agent says in the
  thread "Proposed for this channel: ..."; owners and managers see it inline
  in the thread and on the Instructions tab with **Accept** and **Decline**.
  Accepting writes the revision (actor = the accepter; the proposal row keeps
  the proposer and links the revision). A proposal whose instruction changed
  meanwhile is `superseded`. Pending proposals are never delivered to the
  agent.
- **Undo.** Owners and managers may undo any revision, with the existing
  revision-undo semantics; `undone_by_user_id` records who. No lock: the
  owner/manager gate replaces it.
- **Audit.** `log_safe` with actor, channel, instruction, revision or proposal:
  `chat_channel.instruction_add|update|remove|undo`,
  `chat_channel.instruction_propose|accept|decline`.
- **Capture rules.** The existing isolated extractor over the speaker's own
  message, or `/remember`, only in a mention turn, only from the asker's own
  typed message in that turn, and only while the asker is a current member.
  Never from other members' messages, documents, tool results or Scheduled
  Channel Posts. In a channel, capture writes only to the channel's list (a
  revision for an owner or manager, a proposal for anyone else); it never
  writes a personal instruction. When a statement is clearly about the speaker
  alone, the agent suggests setting it in their private conversation.
- **Delivery and precedence.** A channel seat receives: platform and security
  rules → agent contract → the current message → the channel's instructions →
  instructions the agent owner shared with every user → memory. No member's
  personal instructions. The resolver gets a channel branch with its own header
  ("lasting instructions this team gave you"); limits `max_count`/`max_chars`
  are the personal ones. Instructions never grant tools or access.
- **Switches.** Team instructions work only while both `chat_channels` and
  `standing_instructions` are on; otherwise none are delivered or editable.
- **Erasure.** Deleting a channel erases its instructions, revisions and
  proposals with everything else (§8).
- **Prepared without channels (PR 1).** Behaviour-preserving refactor of the
  store to separate owner from editing actor, accepting only person ownership
  until PR 3.

### 6.1 Instruction, channel memory or agent note: one rule

**A team standing instruction is what people tell the agent to do; channel
memory is what the organisation learned; an agent note is what the agent wrote
for itself.**

| | Team standing instruction | `chat_channel:<C>` memory item | `agent:<A>/chat_channel:<C>` note |
|---|---|---|---|
| What it is | A directive from the team ("report in EUR") | A fact or lesson about the team's work ("Q3 excludes partner deals") | The agent's own working note from this channel |
| Who writes it | Owners and managers, or a member's proposal they accept | The improvement loop proposes from channel threads; a curator approves | The agent, under the agent's `memory_write_mode` |
| What a person writes to | This, always (`/remember`, settings) | Never directly | Never |
| When it is used | Every run in this channel, as instructions, above memory | Every run in this channel, as memory | Every run of this agent in this channel, as memory |
| Who sees it | Members | Members | Members; the agent's owner inspects |

All three reach only this channel's seats. The two memory kinds wait for the
memory work (§8); team instructions do not.

## 7. Scheduled Channel Posts

- **Configured, never inferred.** An owner or manager creates one: name,
  target thread, schedule (the product's schedule grammar), prompt. The target
  thread must be open; closing a target thread is refused
  (`409 thread_is_post_target`) until the post is moved or deleted.
- **Dispatch.** The existing schedule sweep picks due rows and enqueues a turn
  of kind `scheduled_post` into the target thread's queue, with `agent_runs`
  `trigger_kind = 'channel_post'` and `trigger_ref` = the post id.
- **Principal.** The thread's seat under the `ChannelPrincipal` built at run
  time from current members. Never the configurer's or the agent owner's own
  identity.
- **Accountable initiator** is `configured_by_user_id`: their caps, cost
  attribution and the attention Inbox item on failure.
- **Pause safeguards (Jordan's review).** Before every dispatch the sweep
  checks the configurer. If they left the channel, lost CHAT, or lost any
  Channel Scope item, the post pauses (`paused_reason` =
  `configurer_left` | `configurer_lacks_scope`) and **the channel says why**: a
  system message in the target thread and a banner on the Scheduled posts tab,
  without naming the missing item to non-managers. It resumes only when an
  owner or manager takes it over (which makes them the configurer) or the
  configurer's access returns and a manager resumes it. An archived channel or
  an unavailable agent pauses every post the same way.
- **What runs on my budget.** The configurer sees every Scheduled Channel Post
  charged to them, across channels, with status, last run, pause reason and
  cost this month: a "Channel posts on your budget" section on the existing
  agent schedules page (`/agents/schedules`) and
  `GET /api/v1/chat-channel-scheduled-posts?configured_by=me`. From there they
  can pause their own post or hand it to a manager.
- **Output.** The run's final answer is the post, stored as an agent message
  with `asked_by_user_id` = configurer and labelled as scheduled. Exactly-once
  through `chat_channel_post_receipts`, the phase 2 receipt mechanics
  (`producer_key = run:<run_id>:<operation key>`, fingerprint, replay on retry),
  keyed to the thread and message.
- **Footprint check** before storing (§4.5). On refusal nothing is stored, the
  run needs attention for the configurer with the reason, and no content goes
  to anyone.
- No capture, no questions or approvals (they fail the run with a reason), no
  push notification; members see the unread mark.
- Output of a private run is never forwarded to a channel. Webhook and event
  triggers into a channel are out of scope (§12).

## 8. Memory and learning

- **Delivered** into a seat: organisation scopes by the existing intersection
  rule for several readers (`audience_for`), and `agent:<A>` notes the owner
  shared with every caller. Never `user:`, `agent:<A>/user:`, or the owner's
  personal scope.
- **Written:** the agent's memory notebook is write-off in channel runs, and
  channel threads are excluded from session analysis and personal capture,
  until the memory work ships the `chat_channel:<C>` and
  `agent:<A>/chat_channel:<C>` scopes (Jordan R3, memory M10/M11) and speaker
  attribution (M9, #4314, open). Then channel threads join the loop with
  Jordan §7.2–7.5 unchanged.
- **Erasure.** Deleting a channel hard-erases its threads, messages, seats,
  read marks, receipts, turns, Scheduled Channel Posts, and its standing
  instructions with their revisions and proposals; later also its
  `chat_channel:<C>` and `agent:<A>/chat_channel:<C>` items (Jordan §7.5).

## 9. UX

### 9.1 Rail projection

- The Agents section keeps phase 1/2 rows unchanged and adds, under each agent,
  a **Channels** group: the channels the person is a current member of whose
  agent it is, each with an unread dot (any visible open thread unread).
- An agent the person cannot run privately but meets in a channel gets a row
  with only its Channels group and no private-conversation link.
- Data comes from a separate endpoint, `GET /api/v1/chat-channels/rail`;
  `rail_history.js` merges it by `agent_id`. The phase 1 response
  (`GET /api/v1/agent-conversations`) keeps its contract.
- Private conversations and topics are never listed inside a channel, and
  channel threads never inside the private list.

### 9.2 Channel view

- Opening a channel opens its thread list (open threads, closed behind a
  toggle, hidden-thread count) and the selected thread.
- **A thread opens in the existing `/chat` page in channel mode**
  (`/chat?channel_thread=<id>`): speaker labels, the @mention composer and
  "Ask <agent>" toggle, the turn queue state, Ask Privately and Share to
  channel. `/chat` is still Jinja, so per `docs/frontend-spa.md` the change
  stays there; the React live conversation pattern Jordan planned is not built
  for this (§13).
- Live updates: the seat's existing fan-out for the streaming answer plus a
  channel-level stream through `app/coordination` (several gateway replicas).

### 9.3 Create and manage

- `/channels/new` (React `FormPage`): name, agent (only agents the creator can
  run with `allow_in_channels`), scope items, members and groups, with the
  refusal reasons shown inline.
- `/channels/{id}/settings` (React `SettingsArea`): Members, Scope,
  Instructions (list, pending proposals with Accept/Decline, history with actors, undo), Scheduled posts,
  Archive.
- The agent builder shows the owner the `allow_in_channels` setting and the
  channels the agent sits in.
- A user documentation page under `app/user_docs/` with `requires:` the switch;
  the standing-instructions page gains the channel section.

## 10. API, CLI, MCP

REST (`/api/v1`, `require_session_or_user_pat`, membership checked in one
dependency, switch-off answers `404`):

| Route | Purpose |
|---|---|
| `GET, POST /chat-channels` | list mine; create |
| `GET /chat-channels/rail` | rail projection |
| `GET, PATCH, DELETE /chat-channels/{id}` | read; update or archive; delete (owners) |
| `GET, POST /chat-channels/{id}/members`; `PATCH, DELETE …/members/{user_id}` | members, group snapshot add, role, remove or leave |
| `GET, POST /chat-channels/{id}/scope`; `DELETE …/scope/{type}/{rid}` | Channel Scope |
| `GET, POST /chat-channels/{id}/threads` | visible threads plus hidden count; create |
| `GET, PATCH /chat-channel-threads/{tid}` | read; rename, close, reopen |
| `GET, POST /chat-channel-threads/{tid}/messages` | page messages; post (with mention) |
| `POST /chat-channel-threads/{tid}/read` | mark read |
| `POST /chat-channel-threads/{tid}/private` | Ask Privately → Agent Topic id |
| `POST /chat-channel-turns/{turn_id}/stop` | stop a turn |
| `GET, POST /chat-channels/{id}/standing-instructions`; `PATCH, DELETE …/{iid}`; `POST …/standing-instruction-revisions/{rid}/undo` | team instructions (a member's write answers `202` with a proposal) |
| `GET /chat-channels/{id}/instruction-proposals`; `POST …/{pid}/accept`, `POST …/{pid}/decline` | proposals (owners and managers decide) |
| `GET /chat-channel-scheduled-posts?configured_by=me` | posts on my budget |
| `GET, POST /chat-channels/{id}/scheduled-posts`; `PATCH, DELETE …/{pid}`; `POST …/{pid}/run-now` | Scheduled Channel Posts (writes need a session token, as agent schedules) |
| `PUT /agents/{slug}/allow-in-channels` | agent owner opt-in |
| `GET /api/admin/chat-channels`, `POST …/{id}/archive`, `DELETE …/{id}` | admin |

CLI: `agnes channel list|show|create|archive|delete`, `agnes channel thread
list|create|close|reopen`, `agnes channel post <thread> "<text>" [--ask]`,
`agnes channel member add|remove|role [--group <id>]`, `agnes channel scope
add|remove`, `agnes channel instructions list|add|edit|remove|undo|proposals|accept|decline`,
`agnes channel scheduled-post list|add|edit|remove|run`.

MCP foundation tools (PR 2): `channel_list`, `channel_thread_read`,
`channel_post` — an MCP client reads and posts as its person, a member, and can
mention the agent. Membership, scope, instructions, scheduled posts and the
agent opt-in are `_EXEMPT` (management, not agent work). Inside a seat the
agent's tools are the normal ones under the principal; `remember_standing_instruction`
writes to the channel list (§6).

Every route declares its audit posture and a `chat_channel.*` catalog action
for each mutation (channel, member, scope, thread, message, Ask Privately, turn
refusal, instruction, proposal, scheduled post), plus `agent.allow_in_channels`.
The API reference is updated.

## 11. Switch, settings and rollout

- Switch `chat_channels` in `app/switches.py`, default off, needs
  `agent_conversations`. Off: routes `404`, rail group and pages hidden,
  Scheduled Channel Posts not dispatched, data kept.
- Settings in `chat_channels:` of `instance.yaml`, declared in `_KNOWN_FIELDS`,
  read on every call: `max_members` (50), `max_open_threads` (30),
  `max_queued_turns` (3), `max_scheduled_posts` (10),
  `ask_privately_seed_chars` (8000), `message_max_chars` (8000).
- No environment variable, secret, cloud service or outbound destination.
  Same code on cloud and on-prem.
- Rollout: the switch stays off everywhere except dev. The team tries it on
  dev with two test teams, then decides the way forward (pilot, changes, or
  stop). Nothing is turned on in production by this plan.

## 12. Out of scope

- More than one agent per channel, Agent Handoff, delegation from a channel.
- Agents speaking unaddressed, except Scheduled Channel Posts; webhook and
  event triggers posting into a channel.
- Slack linking and outside-readers mode (Jordan R4, stage 5), Telegram,
  Teams, voice.
- Live group sync of members; public or discoverable channels.
- Learning from channels before the memory scopes and M9 land (§8).
- Converting private conversations or Slack per-person sessions into threads.
- The React live conversation pattern and React `/chat`.
- Changing what agent sharing means (catalogue work).

## 13. Differences from Jordan's spec

| Jordan | Here | Why |
|---|---|---|
| Several agents per channel, hand-offs capped at 3 | One agent (D1); no self-trigger | Shared colleague model; hand-offs not needed |
| Thread = one question and its replies, top-level stream | Lasting titled threads, no top-level stream | D1 "several conversations per team"; target for scheduled posts; mirrors Agent Topics |
| Agents speak only when addressed | Plus Scheduled Channel Posts | D4 |
| Seat `user_email` = creator placeholder | Reserved marker matching no account | Fail closed for unswept readers |
| No team instructions | Channel-owned standing instructions, members propose, owners/managers accept | D3 as revised |
| Per-member read state not specified | `chat_channel_thread_reads`, unread follows footprint | Jordan's review |
| Rail: `/channels` index page | Under the agent in the Agents section | D6 |
| New React live conversation pattern first | `/chat` channel mode | Smallest path; pages without a React head stay Jinja |
| Ask Privately seeded with an LLM summary | Seeded with visible messages, quoted | Content is already channel-safe for that person; no extra model call |
| Lost-grant notice names the member to everyone | Names them to owners and managers only | Less exposure of a colleague's access change |

## 14. Build plan

Each PR ships behind `chat_channels`, with its `changelog.d/` fragment, C4
model update (a Chat Channels component and its relationships) and, where
user-visible, the documentation page. Tests follow the repository rule: basic
coverage per feature plus security-property tests (exception 2) named below.

| PR | What ships | Security tests |
|---|---|---|
| **1. Core** | Tables and models; switch and settings; `ChannelPrincipal`, resolver branch on `channel_thread_id`, `PRINCIPAL_TYPES` site sweep; the `user_email` sweep; scope, join (with group snapshot), leave, roles; threads, messages, per-member read state; turn queue with mention-only turns; Thread Footprint visibility and pre-store check; per-person refusals; `allow_in_channels`; REST and CLI; `/chat` channel mode, rail projection, `/channels/new` and settings (members, scope); glossary entries; standing-instructions owner/actor refactor (person only) | agent never reads outside the floor, including after a member loses a grant mid-thread; member never receives a thread whose footprint they lack; Passthrough, row policies and per-document SharePoint refuse; no site treats the principal as one user or as admin; a seat never appears in a per-person list |
| **2. Ask Privately and MCP** | Private Agent Topic with seed; Share to channel; asker notification; MCP `channel_list`, `channel_thread_read`, `channel_post` | seed contains only messages the person may see; MCP never returns a thread outside the caller's footprint |
| **3. Team standing instructions** | `owner_kind = chat_channel`; direct edits by owners and managers; member proposals with one-click accept/decline; undo with actors and audit; capture in mention turns; channel delivery and precedence; settings Instructions tab | no member's personal instruction reaches a seat; a member's capture never changes the list without acceptance; pending proposals are never delivered |
| **4. Scheduled Channel Posts** (last) | Table, sweep dispatch, configurer accountability, pause safeguards with the channel saying why, "on your budget" view, receipts, footprint check, settings tab, attention items | post runs under the channel principal, never the configurer's identity; a configurer who left or lost a scope item pauses the post; refused post stores nothing; retry posts once |

Later, outside this plan: learning from channels (after M9 and the memory
scopes amendment), Slack linking (Jordan stage 5).

## 15. Open risks

- **The `user_email` sweep is wide** (about 190 references in `app/` and
  `src/`). The marker makes misses fail closed, but a miss can still break a
  channel feature quietly; the sweep's classification is the gate for PR 1.
- **Long-lived threads accumulate footprints.** One read of a narrow item hides
  a whole lasting thread from a member who later loses it; a new thread resets
  it. If this hurts on dev, footprint per message is the fallback.
- **Live intersection cost** grows with members × resource types on every
  request. Cap at 50 members; measure on dev.
- **Per-person refusals will be frequent** where row policies are common, and
  a mid-turn membership change discards a costly answer; Ask Privately must be
  quick and the refusal must say why.
- **Proposals pile up** when owners and managers do not decide them; the
  agent keeps working on the accepted list only. Watch on dev; a reminder in
  the Inbox is the likely fix.
- **`/chat` is legacy Jinja**; channel mode adds to what its React migration
  must carry.

## 16. Open questions for Petr

1. Should the agent owner approve each channel the agent is seated in, or is
   the per-agent `allow_in_channels` opt-in enough?
2. Should members need an AGENT grant (permission to run privately) to be in a
   channel, or is membership enough to address the agent there (this design)?
3. Should webhook and event triggers be able to post into a channel (D4 says
   "scheduled/triggered"); if yes, who configures them, given triggers are
   owner-only today?
4. Is one agent per channel permanent, or should the model leave room for a
   second agent later (a `chat_channel_agents` table instead of `agent_id`)?
5. Should thread closing be any member's action (this design) or managers'
   only?
