# Chat Channels: one conversation for several people and several agents — design

Status: approved 2026-10-15. Jordan accepted all four rulings in §2 as
recommended (R1 declared shared floor, R2 no per-person data and Ask Privately,
R3 `chat_channel` memory scopes as the M10 amendment, R4 outside-readers mode).
Shared conversations with agents are built behind a feature flag, default off,
as part of the agent conversations work
([`2026-10-17-team-conversations-design.md`](2026-10-17-team-conversations-design.md)).

Part of the Company Brain effort: Blueprint v5 §09 item 10 ("Channels"), from
Jordan's 14 Oct whiteboard box "Multi-Agents + User(s) = 'Channel' → same
concept as Slack" ([Company Brain Map](https://artifacts.agnes.keboola.systems/p/fjkNri8SCqQLPiIgfo5ZGcF9)).
Related: [#4063](https://github.com/keboola/agnes-the-ai-analyst/issues/4063)
(data access wider than the data's own rules, case 2: a Slack channel answer
shows the mentioner's data to the whole channel), PR
[#4083](https://github.com/keboola/agnes-the-ai-analyst/pull/4083) (the 11 Oct
ruling: one Slack session per mentioner per thread), the unified memory scopes
spec (`2026-10-12-unified-memory-scopes-design.md`), and the Slack co-presence
design (`2026-06-03-slack-agent-expansion-design.md` §6).

## In plain words

**A Chat Channel is a conversation that belongs to a group of people rather
than to one person.** Several colleagues are members. Several agents can be
added. Anyone in it can ask an agent something, everyone in it sees the answer,
and the agents can see what the people said to each other. It works like a
Slack channel: messages at the top, and each question becomes a thread where
the agent answers and people follow up.

Example: a "Q4 pricing" channel with Ana (finance), Ben (sales ops) and two
agents, *Revenue analyst* and *Deal desk*. Ben asks *Revenue analyst* for Q3
discount levels by region. It answers in a thread. Ana replies "exclude the
partner channel", and the agent re-runs. Ben then asks *Deal desk* to draft a
pricing rule from that table, and *Deal desk* can read the thread to do it.

**The hard part is whose data the agent may use.** Today an agent always works
for one person and uses that person's access. In a channel the answer is read
by everyone, so if the agent used Ben's access, Ana would read figures from
tables only Ben may see. That is exactly what happens in Slack today (#4063,
case 2).

**What this spec recommends:** in a channel, an agent may use only data that
*every member* may read. The channel declares that data up front (its **Channel
Scope**: for example, the "Sales" data package). Joining the channel requires
already having access to it, so the agents are never weaker than expected and
nobody ever reads an answer built from data they could not read themselves.
Data that differs per person (tables with per-person row rules, SharePoint
files with their own permissions, a person's own credentials, personal memory)
is never used in a channel. When a question needs it, the agent offers to
answer that person privately instead.

**Who owns what.** The channel owns its conversations, not the person who
started them. Each message records who said it, so the improvement loop credits
the right person and the right agent. Nothing personal is learned from a
channel. What an agent learns in a channel stays in that channel unless a
curator approves it for a wider audience.

**Agents take turns.** An agent only speaks when someone @mentions it, or when
another agent hands over to it in the open. One agent answers at a time. A
hand-over chain is capped (three by default) so agents cannot loop.

**Where it shows up.** First on the web, as a new React page. Later a Slack
channel can be linked to an Agnes channel. Slack channels that are not linked
keep working exactly as they do today, one conversation per person per thread.
MCP and the CLI can read and post in channels.

## 1. Problem

Agnes conversations have exactly one person behind them:

- **A chat session has one owner** (`chat_sessions.user_email`). Its agent runs
  under an `AgentPrincipal` whose authority is (agent scope ∩ owner's grants) ∩
  the caller's grants, and the caller is that one owner, read from the session
  row (`app/auth/pat_resolver.py`). Session analysis, memory capture,
  transcripts and Passthrough reads all assume this single person.
- **Delegation** (`POST /api/v1/agents/{slug}/delegate`) lets one agent hand one
  private sub-request to another, depth 1, under the original caller. Nobody
  else sees it, and it is not a shared conversation.
- **Slack went the other way on 11 Oct.** A channel bound to an agent now gives
  each mentioner their own session on the same thread (migration
  `0271_slack_thread_per_user`, #4083). Two people in one Slack thread talk to
  two separate agent sessions that cannot see each other's turns. Their answers
  still land in the same public thread, built from each mentioner's own access.
- **Web co-drive exists but is narrow.** `app/api/chat_copresence.py` lets two
  or more people drive one session. Its authority is the live intersection of
  their grants (`SessionPrincipal`, `src/grant_intersection.py`), with no admin
  short-circuit. But a co-session is an ephemeral fork, it has no agent, it
  refuses delegation, MCP tools and per-person table policies, and it is only
  reachable from the legacy Jinja chat page.

So there is no place where a team and several agents work through a question
together, and the one surface where several people do meet an agent (a Slack
channel) shows each person's data to everyone else.

## 2. Rulings for Jordan

Four choices change what people can see. Each had a recommendation, and on
2026-10-15 Jordan accepted all four as recommended. Everything else in this
spec is a reversible default.

### R1. Whose access does an agent use in a channel?

**Decided 2026-10-15: the recommendation.**

| Option | What the agent may read | What leaks | Other costs |
|---|---|---|---|
| **A. The asker's** (what Slack does today) | Whatever the person who @mentioned it may read, narrowed by the agent's scope | Every member, and anyone who joins later and scrolls back, reads answers built from the asker's tables, row slices and SharePoint files. #4063 case 2, made permanent. | Each asker needs a separate agent sandbox in the same thread, or files and tool results from one person's turn are readable in the next person's (why #4083 rejected a shared session). Agents cannot build on each other's work across people. |
| **B. The live intersection of members' grants** (what web co-drive does) | Only what every current member may read, recomputed on every request | People who join later read old answers built before they joined, under an intersection that did not include them. | Silently shrinks as members are added; one low-access member or guest makes the agents useless, and nobody can predict what the agent can do today. |
| **C. The channel's own grant** (an admin grants data to the channel) | Whatever was granted to the channel | Every member reads that data through the channel even if RBAC never granted it to them. The channel becomes a second way to grant access, managed outside `/admin/access`. | A new grant holder that every RBAC surface must learn about. |
| **D. Recommended: a declared shared floor** | The **Channel Scope** (declared data items) ∩ the agent's authority ∩ every current member's live grants | Nothing at the grant level: membership requires holding the whole Channel Scope, every turn is re-checked live, and an old thread is shown only to members who hold everything that thread used. | Some questions cannot be answered in the channel. The agent says so and offers a private answer (§6.4). |

**Recommendation: D.** It is B made predictable: the floor is chosen by a
person, shown on the channel, and checked when someone joins rather than
discovered when an answer comes back empty. It also makes one sandbox per agent
per thread safe, because everything in it may be read by everyone in the
channel.

### R2. What happens to data that differs per person?

**Decided 2026-10-15: the recommendation.**

Some data gives each person a different view of the same table or document: a
table access policy that filters rows by `$user_email`, a SharePoint collection
under document-level access, a Passthrough source read with the person's own
credential, a person's own MCP connection, their personal memory, their wallet.
No single "everyone may read this" answer exists for these.

- **Recommended:** never used in a channel. The read is refused with a clear
  reason, and the agent offers **Ask Privately** (§6.4): the same agent, in a
  private conversation, under that person's own access. The person may then
  post the result to the channel themselves, as their own message.
- Alternative: run the read once per member and keep only rows every member
  sees. Correct in principle, but a policy body may not produce comparable rows,
  it multiplies cost by the member count, and SharePoint has no equivalent.
- Alternative: allow it with a disclosure notice, as Slack does today. This is
  option A for this data, and it is the leak #4063 is tracking.

### R3. What may the improvement loop learn from a channel?

**Decided 2026-10-15: the recommendation.**

A channel's content is readable only by its members. Today, a lesson an agent
learns in any session can become company memory after review, and an agent's
own note can reach every later run of that agent, for any caller.

- **Recommended:** add one memory scope, **`chat_channel:<id>`**, delivered
  only into that channel's runs and listed to its members, and one agent
  sub-scope, **`agent:<id>/chat_channel:<id>`**, for notes an agent writes
  while working in the channel. Lessons the loop finds in a channel are
  proposed at `chat_channel:<id>` by default. A curator may widen one to a
  group, the company or the agent's every-caller scope, seeing the channel
  thread's evidence and the data it used. Nothing personal is ever captured
  from a channel.
- Alternative: treat a channel thread like any other session. Lessons go
  through the normal organisation pipeline with no default scope, and an
  agent's notes go to `agent:<id>`. Simpler, but a note learned from the "Q4
  pricing" thread would then reach that agent's runs for people outside the
  channel.

This extends the memory scopes spec (§3 of
`2026-10-12-unified-memory-scopes-design.md`). The memory session that owns
that spec reviewed it on 2026-10-14: it fits the spec's scope grammar and lands
as an **amendment to M10** (scopes on memory items), not as schema of this
spec's own. §7.5 lists what the amendment carries.

### R4. Slack channels with people who are not Agnes users

**Decided 2026-10-15: the recommendation.**

A linked Slack channel's readers are its Slack members. Some may not be linked
to an Agnes account (guests, Slack Connect partners, people who never ran
`/agnes bind`).

- **Recommended:** while any Slack member is not a linked Agnes member, the
  channel runs in **outside-readers mode**: its effective scope narrows to data
  granted to the `Everyone` group, and a notice in the channel says so and names
  the unlinked people's count. Linking them, or removing them from the Slack
  channel, restores the Channel Scope on the next turn.
- Alternative: refuse to link a Slack channel that has unlinked members. Safer
  to reason about, but a single guest blocks the whole channel.
- Alternative: keep the per-mentioner model (option A) for linked channels
  too. This keeps today's leak.

Slack channels that are *not* linked to an Agnes channel are unchanged under
every option: one session per mentioner per thread, as ruled on 11 Oct.

## 3. Outcome

1. **A Chat Channel** holds members, agents, a Channel Scope and threads. A
   person creates one, invites colleagues who hold its scope, and adds agents
   they may run whose owners allow channels.
2. **Agents answer in threads under the shared floor** (R1 option D). An agent
   never reads data some member of the channel may not read, and no member
   reads a thread built from data they lack.
3. **Several agents share a thread.** They speak when @mentioned or handed
   over to, one at a time, each seeing what was said since its last turn.
4. **Per-person data never enters a channel**, and Ask Privately offers it to
   the one person who asked (R2).
5. **The channel owns its threads.** Each message records its speaker. Session
   analysis credits the speaking person and the answering agent. Memory learned
   in a channel stays in it by default (R3).
6. **Web first, then Slack linking, then MCP.** Unlinked Slack channels keep
   today's behaviour.

Non-goals: public or discoverable channels (every channel is invite-only for
now); agents that speak without being addressed; channels on Telegram or
Teams; voice; channels spanning two Agnes instances; merging existing Slack
per-person sessions into channels.

## 4. Concepts

| Term | Meaning |
|---|---|
| **Chat Channel** | A conversation space that belongs to its members: people, agents, a Channel Scope and threads. "Channel" for short inside the chat UI. |
| **Channel Member** | A person in the channel, with role owner, manager or member. Owners and managers change members, agents and scope. |
| **Channel Agent** | An agent added to the channel. It may answer there when addressed. |
| **Channel Scope** | The data items (data packages, tables, collections, metrics) the channel's agents may use. Every member must hold every item. |
| **Channel Thread** | One question and everything said after it. The unit an agent works in, the unit session analysis reads, and the unit that maps to a Slack thread. |
| **Thread Footprint** | The set of data items the agents' turns in one thread actually read. A member sees the thread only if they hold all of them. |
| **Agent Handoff** | An agent addressing another Channel Agent in its answer, which queues that agent's turn in the same thread, in the open. |
| **Ask Privately** | Continuing a channel question in a private conversation with the same agent, under the asker's own access. |

These go into `GLOSSARY.md` → *Chat* as _(not built yet)_ (this PR adds the
two people already need: Chat Channel and Channel Scope).

Naming: "Channel" alone would collide with a Slack channel, an Artifact Watch
channel, a work item's delivery channel, release channels and pub/sub channels.
Following the glossary's qualification rule, the term is **Chat Channel**. The
UI says "Channels" where the chat context makes it unambiguous.

## 5. Identity and access

### 5.1 The Channel Principal

Every agent turn in a channel runs under a new principal kind,
`ChannelPrincipal`, rebuilt live on every request from the database (the token
carries only the session id, as `SessionPrincipal` and `AgentPrincipal` do):

```
effective = resolve_agent_authority(agent)        # agent scope ∩ its owner's/granters' reach
          ∩ channel_scope(channel)                 # declared items
          ∩ ⋂ live_grants(member) for each current member
```

- **No admin short-circuit**, for any member or for the agent owner (as
  `SessionPrincipal` and `AgentPrincipal` today).
- **The asker** (the person whose message triggered the turn) is recorded on
  the principal for accountability: rate limits, spend caps, concurrency caps,
  the `agent_runs` actor and audit. The asker does not widen anything; they are
  a member, so their grants are already in the intersection.
- **Agent owner's personal scope is never lent.** The agent runs on its own
  authority, narrowed by the channel; the owner's personal memory and
  credentials stay out (as for shared agents today).
- **Default-deny everywhere else.** `ChannelPrincipal` joins `PRINCIPAL_TYPES`
  with `internal_tables_reachable = False`. Each enforcement site (query,
  broker, foundation MCP, artifacts, wallet, sharing, delegation) opts in
  explicitly. A site that does not know the type refuses it. A sweep over
  `PRINCIPAL_TYPES` branches proves no site falls through to a single-user path.

### 5.2 Membership keeps the floor true

- **Joining:** a person can be added only if they hold every Channel Scope item
  now. The refusal names the missing items so a manager can either ask an admin
  for the grant or remove the item from the scope.
- **Adding a scope item:** allowed only if every current member holds it. The
  form shows who does not.
- **Losing a grant:** the item drops out of the effective scope on the next
  request (the live intersection), and the channel shows "Ana no longer has
  *Sales*; agents here can't use it until that's fixed". Nothing is silently
  wider.
- **Leaving:** the person loses access to the channel at once. Their past
  messages stay, attributed to them.

### 5.3 Thread visibility

Each Channel Thread records its **Thread Footprint**: the data items its agent
turns read (taken from the same per-request access check that authorised the
read, so it is exact, not inferred from text). A member sees a thread only if
they hold every item in its footprint. In normal use every member sees every
thread. The rule matters in two cases: a member who lost a grant stops seeing
threads that used it, and a person who joins after the scope was narrowed does
not see threads built from the removed item. Their thread list shows "1 thread
uses data you can't read" without content.

The invariant, enforced in one place: **nobody reads, in a channel, an answer
built from data they could not read themselves.**

### 5.4 Per-person data is refused

Under R2's recommendation, these refuse with a typed reason under a
`ChannelPrincipal`, the same way a co-session refuses them today:

- **Table access policies:** `src/access_policy.py` already raises
  `PolicyIdentityUnresolvable` for a principal with several people behind it.
  The channel inherits that behaviour.
- **SharePoint document-level access:** collections under per-document access
  are not eligible Channel Scope items, and a read through one is refused.
- **Passthrough:** a new Session Origin value, `channel`, is in the refused set,
  so `assert_session_id_reads_as_person` refuses every Passthrough read. The
  Session Origin ratchet already moves only toward refused.
- **Personal memory, User Memory, the person's MCP connections, the wallet,**
  and the agent owner's personal notes: never delivered or reachable (§7.3).

The agent sees a refusal it can explain ("that table has per-person rules")
and offers Ask Privately (§6.4).

### 5.5 Who can do what

| Action | Who |
|---|---|
| Create a channel | Anyone with the CHAT grant, while the `chat_channels` switch is on |
| Add or remove members, agents, scope items; rename; archive | Channel owners and managers |
| Add an agent | An owner or manager who may run that agent, and only if the agent's owner allows it in channels (a per-agent setting, default off) |
| Post, @mention an agent, Ask Privately | Any member |
| Read the channel | Members, per §5.3 |
| Admin | List channels, archive or delete one, read its transcript through the existing audited admin transcript tools. No admin reach inside agent turns. |

## 6. Conversations, turns and hand-offs

### 6.1 Threads

- A top-level message starts a thread. An agent's answer is always a reply in
  the thread of the message that addressed it, never a new top-level post.
- An agent's context is its thread only (plus the channel's name and
  description). It never reads other threads. This bounds context size and maps
  one-to-one to Slack threads.

### 6.2 Agent seats

- Each Channel Agent that has spoken in a thread has one **seat**: an ordinary
  chat session (`chat_sessions` row, new surface `channel`, origin `channel`)
  linked to the thread, with its own engine context and sandbox, running under
  the `ChannelPrincipal`.
- Before each turn the seat receives every thread message since its last turn,
  labelled by speaker ("Ana:", "Deal desk:"). The shared transcript (§8) is the
  source of truth; each seat's own `chat_messages` are its engine's view.
- One sandbox per agent per thread is safe because of the shared floor:
  everything in it may be read by every member who can see the thread.

### 6.3 Turn-taking

- **Addressed only.** An agent answers only when a person @mentions it or another
  agent hands over to it. Messages without a mention are people talking to each
  other; they become context for the next agent turn.
- **One agent at a time per thread.** Turns queue in order. A message that
  mentions two agents queues both, in mention order, and the second sees the
  first's answer.
- **Agent Handoff.** An agent may @mention another Channel Agent in its answer
  ("@Deal desk can draft the rule from this table"). That queues the other
  agent's turn in the same thread, visible to everyone, under the same
  principal (with the other agent's authority in place of the first's).
- **Loop limits.** Per human message: at most `chat_channels.max_agent_hops`
  hand-offs (default 3), and no agent takes a second turn in the same chain.
  When the limit is reached the chain stops with a visible note.
- **Questions and approvals** an agent raises mid-turn go to the asker of that
  turn only.
- **Budgets.** A turn counts against the agent's monthly token budget and the
  asker's own spend cap, rate limit and concurrency cap. A hand-off turn counts
  against the asker of the human message that started the chain.

### 6.4 Ask Privately

- Offered on any agent answer, and by the agent itself after a per-person
  refusal (§5.4).
- It opens a private conversation with the same agent under the asker's own
  access (web chat, or a Slack DM for a linked channel), seeded with a summary
  of the thread. The summary is produced under the `ChannelPrincipal`, so it
  contains only channel-safe content (the co-presence "summary seed, never a
  raw clone" rule).
- Nothing flows back automatically. **Share to channel** posts the person's
  chosen text as their own message, labelled "shared from a private
  conversation". The person is accountable for it, as an artifact author is for
  what they publish.

### 6.5 Delegation

Delegation and hand-off differ: a hand-off is a visible turn in the thread;
delegation is a private sub-request whose answer only reaches the thread
through the delegating agent's reply.

- **Stage 1:** delegation from a channel turn is refused
  (`delegation_requires_single_driver`, as from a co-session today).
- **Stage 2:** delegation is allowed, with the child session running under the
  same `ChannelPrincipal` (the child agent's authority in place of the
  parent's). The depth-1 and one-per-turn limits are unchanged. It can never
  run wider than the channel.

## 7. Ownership and the improvement loop

### 7.1 Who owns a thread

The channel owns its threads and seats. No single person is the owner. A
seat's `chat_sessions.user_email` must still hold someone, because many readers
use it today (the broker mints the sandbox's token from it, chat lists filter
on it, session analysis attributes by it). Stage 1 therefore:

- stores the channel's creator there only as a non-null placeholder;
- makes the principal resolver and the broker branch on `channel_thread_id`
  before they read `user_email`;
- hides seats from every per-person list (`/chats`, the recent rail, agent run
  lists of the agent owner);
- sweeps every reader of `chat_sessions.user_email` and classifies each as
  channel-aware or channel-excluded, so no path treats the placeholder as the
  person behind the conversation.

Archiving a channel makes it read-only for its members. Deleting it is a hard
erase, described with its memory consequences in §7.5.

### 7.2 Session analysis

- **One record per Channel Thread**, not per seat, built from the shared
  transcript. `ConversationRecord` gains the channel id, and every turn carries
  its speaker: a person through `Message.author_user_id`, an agent through a
  per-turn agent id. `author_user_id` is added by memory M9
  ([#4314](https://github.com/keboola/agnes-the-ai-analyst/pull/4314)), which is
  not merged on 2026-10-15; stage 4 starts only after it is. No second
  person-author field. The record has no single `user_id`.
- **Speakers are credited.** Memory M9 (#4314) makes a signal's `user_id` the
  author of its evidence turns, so "distinct users" thresholds count the people
  who spoke (built for co-sessions, commit 21528c245a). Channel threads reuse
  it with one change: M9 breaks a tie (owner and guest both typed evidence) in
  the session owner's favour, and a channel thread has no owner, so there the
  tie goes to the author of the earliest evidence turn.
- **Agents are credited per turn.** Facets and outcomes are attributed to the
  agent that produced each turn, so the per-agent improvement loop (ruled
  14 Oct) sees each agent's own work.
- **Signals and proposals carry `agent_id` and `channel_id`.** The speaker on
  each `ConversationRecord` turn is the input for both: a signal's `agent_id`
  is the agent whose turn the evidence came from (or answered), and its
  `channel_id` is the thread's channel. The improvement agent carries both onto
  the proposal, which is how the default `chat_channel:` scope (§7.4) and
  per-agent routing are decided.
- **Who sees it:** admins only, as for every session today. Facets stay free of
  personal data by prompt.
- **Until stage 4**, channel threads are excluded from session analysis and
  memory capture, so nothing is learned under wrong attribution in the
  meantime.

### 7.3 Memory delivered into a channel

A channel's readers are its members, so a seat receives:

- organisation scopes by the existing intersection rule for sessions with
  several people (`audience_for`): `all`, and `group:<id>` only for groups
  every member is in, in memory domains every member holds;
- `agent:<A>` (notes the agent's owner shared with every caller);
- under R3's recommendation, `chat_channel:<C>` and
  `agent:<A>/chat_channel:<C>`.

Never `user:<id>`, never `agent:<A>/user:<id>`, never the agent owner's
personal scope. This follows the memory scopes spec's rule that "a session's
reader set is the people behind it".

### 7.4 Memory learned in a channel

- **Personal capture is off** (no `user_stated_self` signals), as for
  co-sessions in the memory scopes spec.
- **Organisation lessons** follow the normal reviewed pipeline. Under R3 the
  proposal's default scope is `chat_channel:<C>`.
- **An agent's own notes** written in a channel go to
  `agent:<A>/chat_channel:<C>` under R3. The agent's owner can inspect them
  like any notes.
- **Widening is its own action.** Moving an item from `chat_channel:<C>` to a
  group, to `all`, or from `agent:<A>/chat_channel:<C>` to `agent:<A>`, is a
  new curator-confirmed action that shows the source thread and its Thread
  Footprint. It is never automatic and never done by the improvement agent. It
  is built in the memory spec's M13 slot (moving between scopes, `rescope`).

### 7.5 The memory amendment (M10, M11, M13)

What the memory work carries for channels, agreed with the memory session on
2026-10-14:

1. **Scope kind and storage (M10).** `chat_channel` is a scope kind, stored in
   a `scope_chat_channel_id` column added in M10's migration, and read through
   `MemoryReader` like every other scope. The agent sub-scope
   `agent:<A>/chat_channel:<C>` follows when notebooks move into the store
   (M11).
2. **Membership is checked on every read.** `MemoryReader` resolves a reader's
   `chat_channel:` scopes from live channel membership on each read, never from
   a cached list. A member who leaves stops receiving the channel's items at
   once, on every surface (a channel seat, `/memory/items`, the API, the CLI).
3. **Widening** is the curator-confirmed action of §7.4, in the M13 slot.
4. **Erasure.** Deleting a channel hard-erases its threads, messages and seats,
   every item in `chat_channel:<C>` and `agent:<A>/chat_channel:<C>`, and the
   signals, proposals and evidence rows that point at its threads. An item a
   curator already widened out of the channel survives as the approved
   statement it became; its evidence rows from the channel are deleted, and the
   item shows "source deleted" in place of the thread link.
5. **A departed member's evidence turns.** Leaving is not erasure. The person's
   messages stay in the channel, attributed to them, and evidence rows quoting
   them stay on signals and proposals, because they said it to the group. Their
   support still counts toward "distinct users". If the person's account is
   later erased, the existing account-erase path applies to these rows like any
   others.
6. **Attribution.** Signals and proposals carry `agent_id` and `channel_id`
   (§7.2).

## 8. Data model (Postgres only)

New tables, an Alembic revision each stage needs, no DuckDB sibling. On a
DuckDB app-state instance every channel route answers the typed `501
requires_postgres_backend`.

| Table | Purpose | Key columns |
|---|---|---|
| `chat_channels` | The channel | `id, name, description, created_by_user_id, slack_channel_id (unique, nullable), max_agent_hops (nullable override), archived_at, created_at` |
| `chat_channel_members` | People | `channel_id, user_id, role (owner, manager, member), source (web, slack), joined_at, left_at` |
| `chat_channel_agents` | Agents | `channel_id, agent_id, added_by_user_id, added_at, removed_at` |
| `chat_channel_scope_items` | Channel Scope | `channel_id, resource_type, resource_id, added_by_user_id, added_at` |
| `chat_channel_threads` | Threads | `id, channel_id, started_by_user_id, slack_thread_ts, title, footprint (jsonb), created_at, last_message_at` |
| `chat_channel_messages` | Shared transcript | `id, channel_id, thread_id, author_kind (person, agent, system), author_user_id, agent_id, asked_by_user_id, body, slack_ts, created_at` |

`chat_sessions` gains `channel_thread_id` (a seat's link). `Surface` gains
`CHANNEL`. Session Origin gains `channel` (refused). `agents` gains
`allow_in_channels` (default false).

Live updates use the existing fan-out (`LiveSession` sinks and the
`chat-out:{chat_id}` replay stream) at the seat level, plus a channel-level
stream for new messages and thread updates, through `app/coordination` so it
works with several gateway replicas.

## 9. Surfaces

### 9.1 Web (React)

- `/channels` — an `IndexPage`: the channels I'm in, with a quick filter.
- `/channels/{id}` — the conversation: top-level messages, threads, composer
  with @mention, agent answers streaming. No pattern in `web/src/patterns/`
  covers a live conversation yet (`TranscriptView` shows a recorded one, and
  `/chat` is still Jinja). Stage 1 adds a **live conversation pattern** in its
  own PR first, designed so the React `/chat` can reuse it.
- `/channels/{id}/settings` — a `SettingsArea`: members, agents, Channel Scope,
  each with the refusal reasons of §5.2.
- A user documentation page under `app/user_docs/` with `requires:` the switch.

### 9.2 Slack (stage 5)

- **Linking.** A channel owner who is also an admin of the Slack integration
  links an Agnes channel to an allowlisted Slack channel. One-to-one. A Slack
  thread maps to a Channel Thread; a Slack message maps to a channel message.
- **Members come from Slack.** The Slack channel's members are the channel's
  readers. Membership is mirrored from `conversations.members` on link, kept
  current from `member_joined_channel`/`member_left_channel` events, and
  re-checked before each agent turn (short cache, `chat_channels.slack_member_cache_seconds`).
  Linked Slack users become Channel Members with `source = slack`. Unlinked
  members trigger outside-readers mode (R4).
- **Plain replies count.** People's thread replies without a mention are read
  into the thread as context. This needs the `message.channels` /
  `message.groups` event subscriptions and the `channels:history` /
  `groups:history` scopes, added to the Slack app manifest (on-prem uses the
  same manifest).
- **Several agents.** "@Agnes ask Deal desk …" or a Slack mention of an agent's
  display name addresses that Channel Agent. The bot posts each agent's answer
  with the agent's name and avatar.
- **Migration from per-person threads.**
  - Unlinked Slack channels are unchanged (one session per mentioner per
    thread, #4083), bound to an agent or not.
  - Linking is opt-in per Slack channel. If the channel was bound to an agent
    (`agent_scope` `slack_channel` row), that agent becomes the first Channel
    Agent and the binding row is replaced by the link.
  - Existing per-person sessions in that Slack channel are **not merged**:
    merging would show one person's answers, built on their access, to the
    others. They stay readable by their owners. A mention in a thread that
    started before the link continues the per-person model; a new thread after
    the link is a Channel Thread.
  - Unlinking turns new threads back into per-person threads; existing Channel
    Threads stay in the Agnes channel.
- Slack's API host is not yet in `docs/on-prem-deployment.md` Appendix A; stage
  5 adds the row if it is still missing.

### 9.3 MCP and CLI (stage 6 for MCP, with each stage for CLI)

- REST: `/api/v1/channels` (list, create), `/api/v1/channels/{id}` (read,
  update, archive), `/members`, `/agents`, `/scope`, `/threads`,
  `/threads/{tid}/messages` (read, post), `/threads/{tid}/private` (Ask
  Privately).
- CLI: `agnes channel list|show|create|post|archive`, `agnes channel member
  add|remove`, `agnes channel agent add|remove`, `agnes channel scope
  add|remove`.
- MCP foundation tools: `channel_list`, `channel_thread_read`, `channel_post`.
  An MCP client posts **as its person** (a member), never as a Channel Agent.
  Membership, agent and scope changes are not MCP tools (an `_EXEMPT`
  classification with its reason).
- Every new route declares its audit posture and catalog action
  (`channel.create`, `channel.member_add`, `channel.post`, …).

## 10. Configuration and on-prem parity

- One switch, `chat_channels` in `app/switches.py`, default off.
- Settings in the `chat_channels:` section of `instance.yaml`, editable in
  `/admin/server-config`, read on every call: `max_agent_hops` (3),
  `max_members` (50), `slack_member_cache_seconds` (60).
- No new environment variable, secret, cloud service or outbound destination.
  Everything runs on Postgres and the existing coordination layer; Slack is the
  existing optional integration. Cloud and on-prem run the same code.

## 11. Error handling

Every refusal is typed and explained to the person, never a 500:

| Situation | Answer |
|---|---|
| Invite someone missing a scope item | `422 member_lacks_scope` naming the items |
| Add a scope item a member lacks | `422 scope_item_not_shared` naming the members |
| Agent's owner does not allow channels | `403 agent_not_allowed_in_channels` |
| Agent read of per-person data | the read refuses (`principal_unresolvable` / policy refusal); the agent offers Ask Privately |
| Member lost a grant | item drops from the effective scope; channel notice |
| Hand-off limit reached | chain stops with a visible note |
| Linked Slack channel has unlinked members | outside-readers mode notice (R4) |
| Instance on DuckDB app-state | `501 requires_postgres_backend` |
| Switch off | channel routes `404`, nav entry hidden |

## 12. Testing

Under the repository's test rule: basic coverage for each new feature (main use
case, one refusal, one boundary), plus security-property tests (exception 2)
for:

- an agent turn never reads an item outside the shared floor, including after a
  member loses a grant mid-thread;
- a member never receives a thread whose footprint they do not hold;
- Passthrough, table access policies and per-document SharePoint reads refuse
  under a `ChannelPrincipal`;
- no enforcement site treats a `ChannelPrincipal` as a single user or as admin
  (the `PRINCIPAL_TYPES` sweep);
- hand-off chains stop at the limit and never repeat an agent;
- delivered memory never includes a personal or caller-specific scope.

Each runs end to end through the API, as the existing
`tests/test_agent_scope_e2e.py` does for Slack mentions.

## 13. Build plan

Each stage ships behind the `chat_channels` switch and is usable on its own.
The detailed implementation plan is written after this spec is approved.

| Stage | What ships | Depends on |
|---|---|---|
| **0** | This spec, rulings R1–R4 (decided 2026-10-15), glossary entries | — |
| **1. Core** | Tables; `ChannelPrincipal` and the site sweep; membership and scope rules; threads with one agent per thread via @mention; Thread Footprint and visibility; per-person refusals; REST and CLI; the live conversation pattern, then `/channels` pages; user docs. Delegation refused; channels excluded from session analysis. | R1, R2 |
| **2. Several agents** | Seats per agent; turn queue; Agent Handoff with limits; delegation under the channel principal | 1 |
| **3. Ask Privately** | Private continuation with summary seed; Share to channel | 1 |
| **4. Learning** | Thread records with speakers; signals and proposals with `agent_id` and `channel_id`; memory delivery into channel seats; channel threads join session analysis and capture; deleting a channel erases its memory (§7.5) | 1, R3; memory M9 merged (#4314: `Message.author_user_id` and speaker crediting); the memory amendment of §7.5, built by the memory work: the `chat_channel` scope kind and live membership on read in M10, `agent:/chat_channel:` in M11, widening in M13 |
| **5. Slack** | Linking; member mirroring; outside-readers mode; plain-reply context; several agents in Slack; migration rules | 2, R4 |
| **6. MCP** | `channel_list`, `channel_thread_read`, `channel_post` | 1 |

Each stage also updates the C4 model (a Chat Channels component and its
relationships), the API reference and a `changelog.d/` fragment.

## 14. Alternatives considered

- **Extend web co-drive instead of a new concept.** Co-sessions are ephemeral
  forks with no agent and a live intersection that collapses silently (R1
  option B). Channels reuse its pieces (the intersection resolver, the
  multi-sink fan-out, the summary-seed rule) but need persistence, agents,
  declared scope and threads, which would turn co-drive into this design
  anyway.
- **Asker's access, with each thread shown only to members who could read it.**
  Avoids collapse, but the asker's data then sits in the agent's context and
  the next person's follow-up leaks it, threads fragment, and Slack cannot hide
  a thread from some members.
- **A channel as one endless conversation without threads.** Simpler model, but
  agent context grows without bound, and it does not map to Slack.
- **Agents that answer without being mentioned.** Closer to a human colleague,
  but costly and loop-prone; revisit once hand-off limits have data.
