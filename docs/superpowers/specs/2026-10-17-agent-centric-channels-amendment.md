# Agent-centric Chat Channels: amendment proposal to the Chat Channels spec

Status: proposal for Jordan's decision. It amends
[`2026-10-14-chat-channels-design.md`](2026-10-14-chat-channels-design.md)
(approved 2026-10-15). It changes nothing in that spec's rulings R1–R4 and
does not move its build gate (after the 26 Oct Company Brain evidence review;
stage 4 after M9 #4314). Author: Petr Šimeček, 2026-10-17.

## In plain words

Petr's model of agents has three kinds: a **personal** agent (never shared), a
**shared colleague** of a team (one agent, conversations several people write
into), and an agent **hired from a catalogue of professions** (planned
separately). The shared colleague is a Chat Channel with that agent seated in
it. This amendment does not create a second model of shared conversations. It
asks the Chat Channels spec for four additions so the same channels also work
from the agent's side:

1. A channel shows up under its agent in the **Agents** section of the
   navigation, next to the person's private conversation and topics with that
   agent.
2. A channel has **team standing instructions**: what the team tells the agent,
   kept for the team.
3. Optionally, the agent can **post into a channel thread on its own** (for
   example a scheduled report), under strict rules.
4. Today's agent sharing keeps its meaning: permission to run an agent
   privately. It is not channel membership.

## What already exists (merged on `main`)

- **Agent Conversations and Agent Topics.** One private main conversation per
  (person, agent) plus private topics, stored as `chat_sessions` rows with
  `agent_thread` main|topic (migrations 0337, 0341), shown in the Agents
  section with unread marks.
- **`post_to_conversation`.** The posting tool, authenticated by the session
  MCP credential of an executing turn, with durable receipts.
- **Standing instructions** (PR #4733). Kept per (agent, person), with
  owner-shared revisions and an audience rule: private instructions are used
  only in private audiences.

## Amendments

### A1. Agent-centric navigation (presentation only)

- The Agents section lists, under each agent, the channels the person is a
  member of in which that agent has a seat, with an unread mark per channel.
  This is a projection over `chat_channels`/`chat_channel_agents`/membership;
  the channel stays the owner of its threads.
- The person's private main conversation and topics with that agent stay as
  they are, and are never merged into a channel.
- Opening a channel from the agent opens the channel view, not a private
  session.
- Glossary: **Agent Topic** stays private. Shared threads are **Channel
  Threads**.

### A2. Team standing instructions

- **Ownership.** The standing-instructions store gets an owner kind:
  `(agent_id, owner_kind = person | chat_channel, owner_id)`. Every revision
  records a separate editing actor. A channel never gets a fabricated "team
  user".
- **Use.** In a channel run, the channel's instructions for that agent replace
  personal instructions. Owner-shared instructions of the agent still apply
  below them. Precedence: platform → agent contract → current message →
  channel instructions → owner-shared → notes. Instructions never grant access
  and are delivered only to that channel's members' runs.
- **Editing (proposed permission, needs a ruling).** Any current member may add,
  edit or remove a channel instruction. Every change is audited with its actor
  and can be undone. Channel owners and managers can lock the list. Capture
  from chat follows the standing-instructions rules (an isolated extractor over
  the speaker's own message, or `/remember`), and the speaker must be a
  current member.
- **Prepared now, without channels.** A behaviour-preserving refactor that
  separates the owner from the editing actor in the store, accepting only
  person ownership until channels exist.

### A3. Autonomous posting into a channel (optional, needs a ruling)

The approved spec makes unaddressed agent speech a non-goal. If it is wanted
(a scheduled or triggered agent reports into a channel thread):

- an explicit channel and thread target configured by an owner or manager,
  never inferred;
- the run executes under that destination's `ChannelPrincipal`, never a member's
  or the creator placeholder's identity;
- authorship stays with the agent, and the accountable initiator and budget
  holder is the person who configured the target;
- Thread Footprint and member-audience checks are applied before the post is
  stored;
- output of a private run is never forwarded automatically.

Without this ruling, `post_to_conversation` keeps refusing multi-person
principals, as it does today.

### A4. Relationship to today's agent sharing

AGENT grants keep meaning "may run this agent privately". Seating an agent in a
channel requires runnable access plus the agent owner's `allow_in_channels`.
Neither permission exposes private conversations. Moving today's shares to
"offer as a profession" belongs to the catalogue work, not to this amendment.

## Data-model convergence

| Today (private) | Channel (spec §8) |
|---|---|
| main conversation unique on (user_email, agent_id) | unchanged; channels live in `chat_channels` with user-id membership |
| topic = `chat_sessions` row | shared thread = `chat_channel_threads`, messages in `chat_channel_messages`, session = agent seat via `channel_thread_id` |
| one `thread_read_seq` per session | add per-(thread_id, user_id) read state to §8 |
| posting receipts on a personal session | the same receipt mechanics keyed to the channel thread/message, with destination authority rechecked |

## Decisions requested from Jordan

1. Accept A1 (agent-centric projection) and A2 ownership/precedence?
2. A2 editing: any current member with audit and undo, or owners/managers only?
3. A3: allow configured autonomous posting into a channel thread, or keep it a
   non-goal?
4. Add per-member read state to §8?
