# Team conversations with a shared agent (Chat Channels) — design

Status: draft for Petr's review, 2026-10-17. Phase 4 of the agent conversations
work (phase 1: Agent Conversations and phase 2: Agent Topics, both on `main`;
phase 3: Standing Instructions, PR #4733, open). It replaces the amendment
proposal of the same day, folds in Jordan's review of it (PR #4738 comment,
accepted by Petr) and a GPT Astra design review (all 20 points accepted).
Everything is built behind a switch, default off, so the team can try it on dev
and then decide the way forward.

It takes the access model of Jordan's approved
[`2026-10-14-chat-channels-design.md`](2026-10-14-chat-channels-design.md)
whole: R1 and R2 unchanged, R3 as a dependency on the memory work, R4 (Slack)
out of scope. §14 lists every difference and why.

## In plain words

Petr's model has three kinds of agents: a **personal** agent, a **shared
colleague** of a team, and an agent **hired from a catalogue** (planned
separately). This document is the shared colleague.

A team gets one conversation space with one agent in it: a **Chat Channel**.
Inside it the team keeps several lasting **threads**, one per matter ("Q4
pricing", "Weekly numbers"). Every member reads every thread, people talk to
each other freely, and the agent answers only when someone @mentions it. Only
members who may already run the agent privately can @mention it; the others
can still take part in the conversation.

The agent in a channel uses only data that **every member** may read. The
channel declares that data once, at creation (its **Channel Scope**); nobody can
be added who lacks it. If a member later loses part of it, the agent stops
answering until a manager fixes it. Data that differs per person (row-level
policies, per-document SharePoint access, a person's own credentials, personal
memory) is never used; the agent offers **Ask privately** instead.

The agent's answer appears when it is finished and has been checked against the
current members; nothing is streamed while it works. Whoever @mentions the agent
pays for that answer.

Later stages add: the team's own lasting instructions for the agent (owners and
managers decide; other members propose), a **Scheduled Channel Post** into one
chosen thread, and the channel under its agent in the **Agents** section of the
navigation, next to the person's private conversation and topics, with its own
unread mark. Private conversations are never merged into a channel, and sharing
an agent keeps meaning "you may run it privately".

## 1. Decisions taken

| # | Decision |
|---|---|
| D1 | Shared colleague: **one agent per channel**, immutable `agent_id`; several people, several threads. A second agent later gets its own table when approved. |
| D2 | The agent answers **only when @mentioned**. To @mention: current membership + CHAT + permission to run the agent (owner or AGENT grant). Without it a member still talks to the people. |
| D3 | Team standing instructions replace personal ones in channel runs. Owners and managers edit directly (incl. `/remember`); a member's `/remember` or captured message becomes a proposal an owner or manager accepts with one click. Audited, undoable, no lock (revised after Jordan's review). |
| D4 | The agent may post on its own **on a schedule** into a configured thread, under the channel's shared access, never one member's. Webhook and event triggers are later, separate work. |
| D5 | Members are individuals. A group can be added at once as a **snapshot**, no live sync. Someone lacking the Channel Scope cannot be added. |
| D6 | Agent-centric UX: the channel shows under its agent in the Agents section, unread per member, next to the private conversation and topics. Never merged. Agent sharing keeps meaning "may run privately". |
| D7 | One switch, default off; Postgres only. Tried on dev, then decided. |
| D8 | Seating needs the agent owner's per-agent `allow_in_channels` opt-in, which permits use in shared context and on members' budgets. Withdrawing it stops execution in every channel at once. No per-channel approval. |
| D9 | Any member closes or reopens a thread (audited); refused while a turn runs or while an enabled Scheduled Channel Post targets it. Archive, delete and schedules stay privileged. |
| D10 | v1 is conservative: fixed scope, one active turn per thread, answers buffered until authorised, no memory, no instructions, no agent mutations. |

## 2. Glossary decision

**Keep "Chat Channel"** (GLOSSARY.md → *Chat*, entered as _not built yet_).
"Team conversation" is the plain-words description, not a term: "team"
collides with groups and would suggest a team is an account. The UI section
under an agent is labelled **Channels**.

| Term | Change (PR) |
|---|---|
| **Chat Channel** | Amend: one agent; lasting threads; drop "the agents added to it" (1) |
| **Channel Scope** | Amend: fixed at creation in this version (1) |
| **Channel Thread** _(new)_ | One lasting conversation inside a Chat Channel, with a title, its own history and an unread mark per member; closed when its matter is done, reopenable. _Avoid_: topic (an Agent Topic is private), room (1) |
| **Thread Footprint** _(new)_ | The data a Channel Thread's answers may have been built from; a member sees the thread only if they hold all of it. In this version it is the whole Channel Scope (1) |
| **Ask Privately** _(new)_ | Continuing a channel question in a private Agent Topic with the same agent, under the asker's own access (3) |
| **Standing Instruction** | Amend: a Chat Channel keeps its own list, changed by owners and managers, proposed by other members, used instead of personal ones there (4) |
| **Scheduled Channel Post** _(new)_ | An agent run a channel manager sets up to post into one Channel Thread on a schedule, paid by its sponsor, under the channel's shared access. _Avoid_: report (Report action), broadcast (5) |

## 3. Data model (Postgres only)

Alembic revisions only, models in `src/db_pg.py`, one PG-only repository
`src/repositories/chat_channels_pg.py`. DuckDB app-state answers the typed
`501 requires_postgres_backend`.

| Table | Key | Columns | PR |
|---|---|---|---|
| `chat_channels` | `id` | `name, description, agent_id (immutable), created_by_user_id, context_epoch, sealed_reason, archived_at, created_at, updated_at` | 1 |
| `chat_channel_members` | `(channel_id, user_id)` | `role (owner, manager, member), added_by_user_id, added_via_group_id, joined_at, left_at` | 1 |
| `chat_channel_scope_items` | `(channel_id, resource_type, resource_id)` | `declared_as (resource_type, resource_id)`, `policy_state`, `added_at` — the concrete items, expanded once at creation | 1 |
| `chat_channel_threads` | `id` | `channel_id, title, started_by_user_id, message_seq, closed_at, closed_by_user_id, created_at, last_message_at` | 1 |
| `chat_channel_messages` | `id`; unique `(thread_id, seq)` | `channel_id, thread_id, seq, author_kind (person, agent, system), author_user_id, turn_id, body, mentions_agent, shared_from_private, created_at` | 1 |
| `chat_channel_turns` | `id`; partial unique `(thread_id) WHERE status = 'running'` | `thread_id, message_id, kind (mention, scheduled_post), actor_user_id, attempt, lease_expires_at, status (running, done, failed, cancelled, refused), refusal_code, context_epoch, created_at, ended_at` | 1 |
| `chat_channel_read_marks` | `(thread_id, user_id)` | `last_read_seq, updated_at`; plus `chat_channel_members.joined_seq_by_thread` (JSONB, thread id to the thread's last seq when the member joined) | 2 |
| `chat_channel_instruction_proposals` | `id` | `channel_id, action, instruction_id, base_revision_id, text, proposed_by_user_id, source, source_message_id, status (pending, accepted, declined, superseded), decided_by_user_id, revision_id, decided_at, created_at` | 4 |
| `chat_channel_scheduled_posts` | `id`; unique `(channel_id, name)` | `thread_id, name, schedule, prompt, enabled, sponsor_user_id, paused_reason, last_run_at, last_status` | 5 |
| `chat_channel_post_occurrences` | `id`; unique `(scheduled_post_id, scheduled_for)` | `scheduled_post_id, scheduled_for, initiator_user_id, kind (schedule, run_now), turn_id, status, created_at` | 5 |
| `chat_channel_post_receipts` | `producer_key` | as `agent_thread_post_receipts`, keyed to `thread_id` and message | 5 |

Other changes: `chat_sessions.channel_thread_id` (unique where not null),
`Surface.CHANNEL`, Session Origin `channel` (refused); `agents.allow_in_channels`
(default false); in PR 4, `standing_instructions.owner_kind` + `chat_channel_id`
(nullable `person_user_id`, exactly-one-owner check) and
`standing_instruction_revisions.undone_by_user_id`. No `users` row, account or
token is ever created for a channel.

### 3.1 Agent seats

- Each Channel Thread has **one seat**: a `chat_sessions` row with
  `agent_thread = 'channel'`, `channel_thread_id`, the channel's `agent_id`,
  surface and origin `channel`, created on the first turn.
- **`user_email` holds a reserved marker** `channel:<channel_id>` that matches
  no account. It avoids impersonating the creator, and per-person queries
  (`WHERE user_email = :email`) do not match it. It does **not** fail closed
  everywhere: the broker continues with `caller_user_id = None` for an unknown
  email (`app/api/broker.py`), and export selection admits unknown emails
  (`src/repositories/chat_sessions_pg.py`, `src/conversation_export.py`). So
  every surface excludes or authorises seats **explicitly** (§6), and the broker
  refuses a seat request that does not resolve to a `ChannelPrincipal` with a
  running turn.
- **The `user_email` sweep** (Jordan §7.1) runs in PR 1: every reader of
  `chat_sessions.user_email` is classified channel-aware or channel-excluded,
  and the channel-aware ones branch on `channel_thread_id` first.
- **Segment renewal** is reused only after adapting its gates:
  `is_agent_thread` (`app/chat/agent_conversations.py`) accepts `'channel'`, and
  the renewal permission check (`app/chat/manager.py`, today personal-agent run
  permission via the session's user) uses the channel admission rule (§5.1) for
  the turn actor instead of the marker.
- `chat_channel_messages` is what members read; the seat's `chat_messages` are
  the engine's view. The seat keeps an ingestion cursor (last thread seq fed);
  before each turn it receives thread messages after the cursor, each bound to
  its author ("Ana:"), never re-attributed when batched.

### 3.2 Per-member read state (PR 2)

- **Sequence marks.** A read position is a message `seq` per (thread, member), not a message id. The effective position is the greater of the member's **join baseline** and their explicit mark. Unread = messages with a higher `seq`.
- **Join baseline.** When a member is added, `chat_channel_members.joined_seq_by_thread` records every thread's last `seq`, closed threads included, in the same transaction and under the same channel lock that every message insert and membership change takes, so a join racing a post gets an exact baseline. A thread missing from the map was created after the join and starts at 0. A rejoin after leaving takes a fresh snapshot; adding someone who is already a member leaves the snapshot alone.
- **Marks.** `POST /chat-channel-threads/{tid}/read {seq}` is allowed only for a member who can read the thread. It is one atomic `GREATEST`, so it never moves backwards, and a `seq` beyond the thread's last message is `422 read_beyond_thread`. Posting a message moves the author's mark in the same transaction as the insert, also when the mention's turn is then refused. The client sends a mark only for messages it actually displayed while the tab was visible, and holds it back while an unread stretch above the loaded page has not been shown.
- **Unread follows visibility.** One function decides both reading and unread (`rules.readable_refusal`): a thread or channel the member cannot open (§4.4) never counts as unread anywhere. A blocked channel still shows history to a member who keeps reaching the whole scope; a sealed one hides it from everyone; a member who lost chat access, lost part of the scope or was removed gets no unread and no thread content.

## 4. Authority model

### 4.1 Channel Principal and capability allowlist

Every seat request runs under a `ChannelPrincipal`, rebuilt from the database on
every request; the seat credential carries only the session id, the turn id and
its attempt:

```
effective = resolve_agent_authority(channel.agent)
          ∩ concrete Channel Scope items
          ∩ ⋂ reach of every current member      (package-aware)
```

- Member reach uses the package-aware resolver (`reach_resolver` /
  `resolve_caller_authority` in `src/agent_scope_intersection.py`), not
  `_allowed_ids_for_user` or `compute_grant_intersection`, which return explicit
  grant ids and drop package-granted tables.
- Fields: `session_id, channel_id, thread_id, agent_id, member_user_ids,
  turn_id, actor_user_id, intersection`. No admin short-circuit.
- **Not added to `PRINCIPAL_TYPES`.** Generic resource checks accept any
  principal whose intersection holds the id (`app/auth/access.py`), which is not
  default deny. Instead every check refuses a `ChannelPrincipal` unless the
  capability is on one explicit allowlist, `CHANNEL_CAPABILITIES`:

  | Allowed in v1 | Refused in v1 (`channel_capability_not_allowed`) |
  |---|---|
  | read-only query over concrete scope items; catalog, schema and describe over them; metric definitions in scope; user documentation tools | every write or agent mutation; artifacts; memory read and write; standing-instruction capture; delegation; `post_to_conversation`; snapshots and uploads; data apps; MCP connections and OAuth credentials; wallet and payments; sharing; Passthrough; web egress beyond the platform default |

- The sweep covers both the generic path and class-specific consumers (for
  example memory audience resolution in `src/corporate_memory/delivery.py`
  branches on principal classes) and proves each refuses a `ChannelPrincipal`
  outside the allowlist.
- The turn actor never feeds personal-credential resolution. Row-policy
  evaluation already refuses unknown principal shapes (`src/access_policy.py`).

### 4.2 Fixed scope and its expansion

- The creator declares the Channel Scope at creation: data packages, tables,
  metrics and knowledge collections they reach and the agent reaches. It is
  **fixed**: changing it means a new channel (scope edits with context
  invalidation are later work, §13).
- Declared items are **expanded once** into concrete items (a package becomes
  its tables at that moment). Later package membership changes do not redefine
  the scope: a table added to the package is not in it; a table removed from the
  package stays in it and must still be reached by every member.
- Each concrete item records its `policy_state` at creation: no row-level
  policy, no per-document access. Items that already have one are not eligible.

### 4.3 Membership and permission to @mention

- **Add a person:** owners and managers. The person must exist, be active,
  hold CHAT and reach every concrete scope item now; otherwise
  `422 member_lacks_scope` (items named to managers) or `member_lacks_chat`.
  `max_members` (50).
- **Add a group (PR 3):** expands current members once; qualifying people are
  added with `added_via_group_id`; the response lists refusals. No sync.
- **@mention** additionally needs permission to run the agent (D2), checked
  live at admission; without it the composer explains whom to ask and the
  message is posted without a turn (`403 mention_requires_agent_access` from the
  API).
- **Leave or removal:** access ends at once (§4.6). Past messages stay,
  attributed. The last owner cannot leave without naming another owner.
- **Seating the agent:** the creator can run it and its owner set
  `allow_in_channels` (`403 agent_not_allowed_in_channels`). Withdrawal or
  deletion of the agent stops execution (§4.6) and makes the channel read-only
  (`409 channel_agent_unavailable`).

### 4.4 Thread Footprint and visibility (conservative)

- In v1 every thread's footprint is the **entire concrete Channel Scope**. No
  per-read footprint is recorded; nothing an agent reads in the channel can lie
  outside it.
- A member may read the channel (thread list, messages, unread, Ask Privately
  seed) only while they reach every concrete scope item. Checked live on every
  read and again at every publication (§5.3).
- **Channel blocked:** if any current member stops reaching an item, no turn is
  admitted for anyone (`409 channel_scope_not_shared`) and that member cannot
  read the channel. Members see "a member lost access to part of this channel's
  data; the agent is paused"; owners and managers see who and which item.
  Resolved by removing the member or restoring the grant.
- **Channel sealed:** if any item's `policy_state` changes (a row-level policy
  attached, per-document access turned on), the channel's history is hidden from
  every member, turns stop, `sealed_reason` is set and managers see why. Earlier
  answers were built from unrestricted reads that the new rule would no longer
  allow. Resolved by restoring the item's previous rule (unseals) or archiving.
- Admins read sealed or blocked channels only through the audited admin
  transcript tools.

Invariant: nobody reads, in a channel, an answer built from data they could not
read themselves under the data's current rules.

### 4.5 Context invalidation

- A seat holds earlier tool results, files and transcript, and a respawn
  restores conversation history. Live checks block new reads only.
- Any event that narrows what the channel's answers may be built from bumps
  `chat_channels.context_epoch`: a policy change (seal), the agent losing a
  scope item, unsealing. On the next turn every seat starts a fresh segment and
  sandbox; restore replays only channel messages members can see, never
  pre-epoch tool results or files. A running turn from an older epoch cannot
  publish (§5.3).

### 4.6 Revocation execution contract

Events: a member removed or leaving; a member losing CHAT, a scope item or
their account; the turn actor losing permission to run the agent; the agent's
owner withdrawing `allow_in_channels`, deleting the agent or being deactivated;
the channel archived, blocked, sealed or deleted; the switch turned off.

1. **Admission** checks every condition in one transaction (§5.1).
2. **Every broker and tool request** rebuilds the principal and revalidates
   all of them (as agent-token resolution checks owner and caller activity in
   `app/auth/pat_resolver.py`); any failure refuses the request.
3. **Pending work** (a due Scheduled Channel Post occurrence) is cancelled or
   paused with the reason.
4. **A running turn** that no longer qualifies is cancelled: its attempt is
   fenced so the seat credential stops resolving, the sandbox is stopped, the
   buffered answer is discarded, and the thread gets a system note without
   content.
5. **Streams** of a removed or no-longer-qualifying member are disconnected on
   every gateway replica via a coordination message
   (`chat-channel-revoke:{channel_id}`); each frame is also re-authorised
   before it is sent.

### 4.7 Per-person data and Ask Privately

Refused, with a typed reason the agent can explain: tables with a row-level
policy (`PolicyIdentityUnresolvable`), per-document SharePoint collections,
Passthrough (origin `channel`), a person's MCP connections and OAuth
credentials, personal memory and User Memory, any member's personal Standing
Instructions, the wallet, the agent owner's personal scope and notes.

**Ask Privately (PR 3)**, offered on every answer and after such a refusal, to
members who can run the agent: opens a private Agent Topic "From <channel>:
<thread>" (or the Agent Conversation when topics are off), seeded with the
thread's last messages the person can see (`ask_privately_seed_chars`, 8000),
quoted and labelled, plus their question. No LLM summary. Nothing flows back
automatically; **Share to channel** posts the person's chosen text as their own
message, `shared_from_private`, labelled.

### 4.8 Who can do what

| Action | Who |
|---|---|
| Create a channel | Anyone with CHAT and permission to run the agent, while the switch is on |
| Rename, members, roles, archive; team instructions, proposals, undo (PR 4); Scheduled Channel Posts (PR 5) | Owners and managers (roles: owners) |
| Create a thread, post, close, reopen (D9) | Any member |
| @mention the agent; Ask Privately | Members who may run the agent (D2) |
| Delete (hard erase) | Owners, admins |
| Admin | List, archive, delete; read a transcript through the audited admin tools. Not a member; no reach inside turns. |

## 5. Turns

### 5.1 Admission: one active turn per thread

- A turn starts only from a person's message that mentions the channel's agent
  (`@<agent-slug>` or the composer toggle). Agent, system and scheduled messages
  never start one.
- **v1 has no queue.** In one transaction: lock the thread row; refuse if a turn
  is running (`409 channel_thread_busy`, "the agent is answering, try when it
  finishes"); verify the actor's membership, CHAT and agent permission, every
  member's reach, the channel not archived, blocked or sealed, the agent
  available, the switch on and the thread open; insert the turn (`attempt = 1`,
  `lease_expires_at`, current `context_epoch`). The posted message is stored
  either way.
- Closing a thread takes the same lock and is refused while a turn runs (D9).

### 5.2 The turn actor

- `actor_user_id` is fixed at admission and never changes. Billing, admission
  reservations, rate limits, concurrency caps and audit all key on it, not on
  the seat. The concurrency cap counts the actor's running channel turns next
  to their sessions (today it enumerates sessions by user, which never matches a
  marker seat).
- LLM usage is attributed by `turn_id` → actor, so usage that arrives late,
  after the next turn started, still lands on the right person. Cost rows carry
  actor, agent and `channel_id`.
- The agent's `token_budget_monthly` and the actor's spend cap are checked at
  admission and on each broker call. They are guardrails, not atomic
  reservations (`app/api/broker_agent_policy.py`); one turn can overshoot by
  its own usage.
- Questions and approvals: none in v1 (writes are not allowlisted); when later
  allowed they go to the actor only. Stop: the actor and managers.

### 5.3 Buffered answers and publication

- **No streaming of channel answers in v1.** The existing fan-out sends frames
  to every sink before recording replay (`app/chat/manager.py` `_broadcast`), so
  a member revoked mid-turn could receive content. Seats therefore broadcast
  nothing to members: tool calls, tool results, approval previews, errors and
  partial text stay in the seat. Members see a contentless "working" state.
- **Publication** happens once, at the end, in one transaction: lock the thread;
  check the turn is still the running one with this attempt (fencing) and the
  current `context_epoch`; recheck every condition of §5.1 and every recipient's
  visibility; insert the agent message, advance `message_seq`, mark the turn
  `done`. Replay and delivery to each recipient are authorised by the same check.
- A failed check stores nothing: the turn ends `refused` with a code and the
  thread shows a system note without content. Errors shown to members are typed
  codes, never raw tool output.
- **Crash recovery:** a turn whose lease expires is marked `failed` by the
  sweep and the thread is free again; a late publication from it is fenced out.
- The actor gets a live notification when the answer lands; others get the
  unread mark (PR 2).

## 6. Explicit exclusions

Seats and channel messages are excluded or authorised explicitly on every
surface, never by relying on the marker:

| Surface | Rule |
|---|---|
| Session analysis, facets, memory signals, personal capture | excluded (`surface = channel` filter) until the memory work (§9) |
| Conversation export, chat search, `/chats`, recent rail, personal stats | excluded |
| Agent run history (`agent_runs`, run details, run chat recording) | channel turns record metadata only: time, status, tokens, cost, actor. Prompt, summary, outcome and transcript are not stored on the run, and run chat recording (`app/chat/agent_run_chat.py`) is off. Content is read only through the channel, under membership and visibility, even for an agent owner who once took part. Billing visibility never implies content visibility. |
| LLM cost and usage views | show cost to the actor, the agent owner and admins; never message content |
| Admin transcript tools | audited read, as today |

A whole-surface sweep over the running app proves no listed surface returns
seat content to a non-member.

## 7. Team standing instructions (PR 4)

Built on PR #4733's store (open), not beside it.

- **Owner kind** `chat_channel`, `chat_channel_id`, the channel's agent,
  `person_user_id` NULL. No fabricated team person.
- **Direct edits** by owners and managers (settings, API, CLI, `/remember`,
  capture from their own message in a turn they started); the revision's
  `created_by_user_id` is them.
- **Proposals** from any other member (`/remember`, capture, any surface). The
  agent says "Proposed for this channel: ..."; owners and managers see it inline
  and on the Instructions tab with **Accept** / **Decline**. Each proposal
  carries `base_revision_id`; accept fails `409 proposal_stale` if the
  instruction moved on (the proposal becomes `superseded`). Accept and decline
  are atomic (row lock, one decision) and check the decider's role live.
  Pending proposals are never delivered.
- **Undo** by owners and managers, existing semantics, `undone_by_user_id`.
- **Audit** via `log_safe`: `chat_channel.instruction_add|update|remove|undo|propose|accept|decline`.
- **Capture rules.** Today capture checks the sender against the session's
  email (`src/standing_instructions/capture.py`) and locks per person
  (`src/repositories/standing_instructions_pg.py`); PR 4 adds a channel branch:
  the sender is the turn actor, matched by message id and `author_user_id` of
  the channel message that started the turn, never a message from batched
  context; the lock key is per channel. Never from other members' messages,
  documents, tool results or scheduled posts; never a personal instruction.
- **Delivery and precedence:** platform and security → agent contract → current
  message → channel instructions → instructions the agent owner shared with
  every user. No member's personal ones. Own header; existing limits. Needs
  `standing_instructions` on too.
- **Visibility.** The list is readable by members who may read the channel.
  When footprints become per-thread (later), an instruction captured in a thread
  inherits that thread's footprint.

### 7.1 Instruction, channel memory or agent note: one rule

**A team standing instruction is what people tell the agent to do; channel
memory is what the organisation learned; an agent note is what the agent wrote
for itself.** A person only ever writes the first.

| | Team standing instruction | `chat_channel:<C>` memory item | `agent:<A>/chat_channel:<C>` note |
|---|---|---|---|
| What | A directive ("report in EUR") | A fact or lesson ("Q3 excludes partner deals") | The agent's working note |
| Who writes | Owners and managers; accepted proposals | Improvement loop proposes; a curator approves | The agent |
| Used | Every run in the channel, as instructions | Every run in the channel, as memory | Every run of this agent in the channel |
| Available | PR 4 | after the memory work (§9) | after the memory work (§9) |

All three reach only this channel's seats and only members who may read it.

## 8. Scheduled Channel Posts (PR 5, last)

- **Configured, never inferred.** An owner or manager sets name, target thread,
  schedule (the product's schedule grammar) and prompt; the target must be open.
- **Sponsor.** `sponsor_user_id` pays and is accountable. A manager who changes
  the prompt, schedule or target **becomes the sponsor** (the form says so).
  **Run now** is charged to whoever clicks it. Sponsor eligibility (member, CHAT,
  permission to run the agent, reach of the scope) is rechecked when execution
  starts, not only at dispatch.
- **Occurrence identity.** Each due tick inserts one
  `chat_channel_post_occurrences` row, unique on `(scheduled_post_id,
  scheduled_for)`, before anything runs; a retry reuses it. The receipt key is
  `occurrence:<id>`, so one occurrence posts at most once even across run ids.
  The scheduler's cadence machinery is reused; its execution payload (a fresh
  job under the owner's identity, `app/api/agent_schedules.py`) is not.
- **Execution** is a turn of kind `scheduled_post` in the target thread under
  the `ChannelPrincipal`, actor = the occurrence's initiator, through §5.1
  admission (a busy thread retries the occurrence at the next sweep, up to a
  limit, then records `skipped_busy`) and §5.3 publication.
- **Pause safeguards (Jordan).** If the sponsor leaves, loses CHAT, agent
  permission or a scope item, the post pauses (`sponsor_left` |
  `sponsor_lacks_access`) and **the channel says why** in the target thread and
  on the Scheduled posts tab, without naming items to non-managers. Archive,
  block, seal or agent withdrawal pause every post.
- **On my budget.** The sponsor sees every post charged to them across channels
  (status, last run, pause reason, cost this month) in a section of
  `/agents/schedules` and at `GET /api/v1/chat-channel-scheduled-posts?sponsor=me`,
  and can pause their own post.
- Closing a thread targeted by an enabled post is refused
  (`409 thread_is_post_target`). Output of a private run is never forwarded.

## 9. Memory and learning

- **v1 delivers no memory into seats**: no corporate memory, no agent notes
  (notes are materialised before spawn, corporate memory separately; neither is
  covered by the scope footprint). The agent notebook is write-off.
- Channel threads stay excluded from the learning loop (§6) until the memory
  work ships `chat_channel:<C>` and `agent:<A>/chat_channel:<C>` (Jordan R3,
  M10/M11) and speaker attribution (M9, #4314, open). Then Jordan §7.2–7.5 apply,
  and anything derived from a thread inherits that thread's visibility.
- **Erasure.** Deleting a channel hard-erases threads, messages, seats, turns,
  read marks, instructions with revisions and proposals, scheduled posts,
  occurrences and receipts; later also its memory scopes (Jordan §7.5).

## 10. UX

- **PR 1** has no web UI: REST and CLI only, for dev testing.
- **PR 2, rail projection.** Under each agent in the Agents section, a
  **Channels** group lists the person's channels with that agent, each with an
  unread dot (visible threads only). An agent the person meets only in channels
  gets a row with just that group. Data from `GET /api/v1/chat-channels/rail`,
  merged by `agent_id` in `rail_history.js`; the phase 1 endpoint keeps its
  contract. Private conversations and channel threads never mix.
- **PR 2, channel view.** Thread list (open; closed behind a toggle) and the
  selected thread in the existing `/chat` page in channel mode
  (`/chat?channel_thread=<id>`): speaker labels, mention toggle (disabled with
  a reason for members who cannot run the agent), the busy and working states,
  then the finished answer. `/chat` is Jinja, so the change stays there.
- **PR 2, manage.** `/channels/new` (React `FormPage`) and
  `/channels/{id}/settings` (React `FormPage`: name, Members, Scope
  (read-only), Archive and Delete in its danger zone; Instructions in PR 4,
  Scheduled posts in PR 5; `SettingsArea` is built over the server-config
  setting registry and cannot hold a member list). The agent builder
  shows `allow_in_channels` and the channels the agent sits in. A user
  documentation page with `requires:` the switch.
- **Live updates by polling, not a stream (amendment to the earlier design).** While a thread is open and the tab visible, the channel view polls `GET …/messages?after_seq=N` every 3 s, every 15 s while the tab is hidden, with jitter, never two polls at once, backing off on errors and refreshing at once when the tab returns to the foreground. The response carries the thread's content-free running turn (id, status, who asked) so a turn another member started is seen. A message or a started turn can therefore show up 3 s late, 15 s for a background tab; the user documentation says so. Every poll is an ordinary authorised read, so a revoked member's next poll answers 404 or 409 and the view clears what it shows. A channel-level stream through `app/coordination` stays later work.

## 11. API, CLI, MCP

REST under `/api/v1`, membership and visibility checked in one dependency,
switch off answers `404`:

| Route | Purpose | PR |
|---|---|---|
| `GET, POST /chat-channels`; `GET, PATCH, DELETE /chat-channels/{id}` | list, create, read, rename or archive, delete | 1 |
| `GET, POST /chat-channels/{id}/members`; `PATCH, DELETE …/{user_id}` | individuals, roles, remove or leave | 1 |
| `GET /chat-channels/{id}/scope` | the fixed concrete scope | 1 |
| `GET, POST /chat-channels/{id}/threads`; `GET, PATCH /chat-channel-threads/{tid}` | threads; rename, close, reopen | 1 |
| `GET, POST /chat-channel-threads/{tid}/messages` | page; post (mention starts a turn or `409 channel_thread_busy`) | 1 |
| `GET /chat-channel-turns/{id}`; `POST …/stop` | turn state; stop | 1 |
| `PUT /agents/{slug}/allow-in-channels` | owner opt-in | 1 |
| `GET /api/admin/chat-channels`, `POST …/{id}/archive`, `DELETE …/{id}` | admin | 1 |
| `GET /chat-channels/rail`; `POST /chat-channel-threads/{tid}/read`; `GET /chat-channels/agent-options` and `…/agent-options/{agent}/scope` | rail, read marks, what the caller may seat and declare | 2 |
| `POST /chat-channels/{id}/members` with `group_id`; `POST /chat-channel-threads/{tid}/private` | group snapshot; Ask Privately | 3 |
| `…/standing-instructions`, `…/standing-instruction-revisions/{rid}/undo`, `…/instruction-proposals/{pid}/accept\|decline` | team instructions | 4 |
| `…/scheduled-posts`, `…/{pid}/run-now`, `GET /chat-channel-scheduled-posts?sponsor=me` | scheduled posts (writes need a session token) | 5 |

CLI follows each PR: `agnes channel list|show|create|archive|delete`,
`agnes channel member add|remove|role`, `agnes channel thread
list|create|close|reopen`, `agnes channel post <thread> "<text>" [--ask]`, then
`--group`, `agnes channel ask-privately`, `agnes channel instructions …`,
`agnes channel scheduled-post …`.

MCP: management is `_EXEMPT`; read and post tools for an MCP client acting as
its person are later work. Every route declares its audit posture and a
`chat_channel.*` catalog action per mutation, plus `agent.allow_in_channels`;
the API reference is updated.

## 12. Switch, settings and rollout

- Switch `chat_channels` in `app/switches.py`, default off, needs
  `agent_conversations`. Off: routes `404`, UI hidden, running turns cancelled
  (§4.6), schedules not dispatched, data kept.
- `chat_channels:` settings in `instance.yaml`, declared in `_KNOWN_FIELDS`,
  read on every call: `max_members` (50), `max_open_threads` (30),
  `turn_lease_seconds` (900), `message_max_chars` (8000), then
  `ask_privately_seed_chars` (8000), `max_scheduled_posts` (10).
- No environment variable, secret, cloud service or outbound destination; same
  code on cloud and on-prem.
- Rollout: on only on dev. The team tries it with two test teams, then decides
  the way forward. Nothing is turned on in production by this plan.

## 13. Out of scope

- Scope changes after creation (need per-change context invalidation and
  precise footprints); per-read footprints.
- Streaming channel answers; a turn queue (FIFO) with crash-safe claims.
- More than one agent, hand-offs, delegation; agent writes and approvals.
- Webhook and event triggers into a channel (external initiators, payload
  trust, replay and sponsorship are their own work).
- Memory in channels before the memory work; MCP read and post tools.
- Slack linking and outside readers (Jordan R4), Telegram, Teams, voice.
- Live group sync; public or discoverable channels; converting private
  conversations into threads; the React `/chat`.

## 14. Differences from Jordan's spec

| Jordan | Here | Why |
|---|---|---|
| Several agents, hand-offs capped at 3 | One immutable agent, no self-trigger | D1 |
| Per-question threads, top-level stream | Lasting titled threads | D1; scheduled-post target |
| Scope editable; footprint recorded per read | Scope fixed; footprint = whole scope | Review: exact footprints miss notes, memory, policy changes |
| Live intersection shrinks silently | Channel blocked until fixed; sealed on policy change | Review: cached context and policy changes |
| Members can address any channel agent | @mention needs permission to run the agent | Review Q2; sharing stays unchanged |
| `ChannelPrincipal` joins `PRINCIPAL_TYPES` | Explicit capability allowlist | Review: generic checks are not default deny |
| Grant intersection | Package-aware reach | Review: packages |
| Turn queue | One active turn, busy refusal | Review: queue needs claims and recovery first |
| Streamed answers | Buffered, authorised at publication | Review: fan-out precedes checks |
| Asker on principal | Immutable turn actor drives billing and caps | Review: marker seats escape caps |
| Seat `user_email` = creator | Marker plus explicit exclusions | Fail safer; marker alone is not enough |
| Agents speak only when addressed | Plus Scheduled Channel Posts with sponsorship | D4 |
| No team instructions | Channel-owned, members propose | D3 |
| `/channels` index; React live pattern | Under the agent; `/chat` channel mode | D6; smallest path |

## 15. Build plan

Each PR ships behind `chat_channels` with its `changelog.d/` fragment, C4 model
update and, where user-visible, the documentation page. Tests follow the
repository rule: basic coverage per feature plus the security-property tests
(exception 2) named here, run end to end through the API.

| PR | What ships | Must be proven before the next PR |
|---|---|---|
| **1. Smallest viable channel** | PG tables; individual membership; one agent; threads and messages; REST + CLI; fixed expanded scope with package-aware reach; `ChannelPrincipal` with capability allowlist and both sweeps; one active turn per thread with busy refusal, lease and fencing; buffered answers and authorised publication; conservative footprint, block and seal; context epoch; explicit exclusions (§6) and the `user_email` sweep; revocation contract (§4.6); turn-actor charging; segment-renewal gates; `allow_in_channels`; glossary. No memory, instructions, schedules, triggers, agent mutations, group add, UI, Ask Privately. | two users see only what both may read; revocation during a running turn publishes nothing and disconnects the stream; a policy attached to a scope table seals history; run details and exports never return channel content to a non-member; cost and caps land on the turn actor; no surface outside the allowlist serves a `ChannelPrincipal` |
| **2. Web** | `/chat` channel mode, rail projection, read marks with unread following visibility, `/channels/new` and settings, documentation | unread never shows a thread the person cannot open |
| **3. Group add and Ask Privately** | group snapshot add with refusal list; Ask Privately into an Agent Topic; Share to channel | seed holds only messages the person may see |
| **4. Team standing instructions** | owner kind, direct edits, proposals with base revision and atomic decisions, undo, audit, channel capture branch, delivery | pending proposals never delivered; capture never takes another member's text; role checked at decision time |
| **5. Scheduled Channel Posts** | posts, sponsorship, occurrences, receipts, pause safeguards with the channel saying why, on-my-budget view | one occurrence posts once; editing makes the editor the sponsor; a paused sponsor never pays |

Later: memory in channels, MCP tools, scope changes, streaming, queue, Slack.

## 16. Open risks

- **The `user_email` sweep is wide** (about 190 references in `app/` and
  `src/`); a missed reader is the most likely leak. It gates PR 1.
- **Blocking is coarse.** One member losing one item pauses the agent for the
  whole channel; managers must act. Acceptable for a dev trial; precise
  footprints are the later fix.
- **Buffered answers feel slow** on long turns; the working state must be clear.
- **Budget overshoot**: monthly limits are not reservations; a turn can exceed
  them by its own usage.
- **Live reach cost** grows with members × resource types per request; cap 50,
  measure on dev.
- **Proposals pile up** if owners and managers do not decide them.
- **`/chat` is legacy Jinja**; channel mode adds to its React migration.

## 17. Open questions

None blocking. The five earlier questions are decided (D1, D2, D4, D8, D9).
