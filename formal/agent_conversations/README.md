# Agent conversations and topics (TLA+)

`AgentConversations.tla` models agent conversations (phase 1) and agent topics (phase 2) under concurrency:

- one main conversation per (person, agent);
- topics with an open-topic limit;
- the posting service with durable receipts;
- interactive turns with the unseen-post cursor;
- unread sequence numbers;
- personal-agent delivery into the main conversation, racing the D5 fallback.

The header maps every action to the code. Run the whole directory with `formal/run_tlc.sh formal/agent_conversations`, or one config from this directory:

    java -cp ~/.local/share/tla/tla2tools.jar tlc2.TLC -deadlock -config AgentConversations.cfg AgentConversations.tla

A config whose first line is `\* EXPECT: violation <Invariant> — <reason>` documents a fixed race (`__pre_fix_*` and the other switch variants) or an accepted limit. It passes only when TLC reports exactly that invariant violated.

## Abstractions

- **People and agents.** One person `p` talks to two agents:
  - `a`: p's personal agent, and the agent topics are opened with;
  - `b`: owned by `o`, reached by a delegated child session that p's turn spawned.
- **Threads** are slots `1..MaxThreads`.
- **Transactions, crashes and retries.** A database transaction is one step. A crash before commit is a step that never happened. A crash after commit is a commit whose reply was lost. Both therefore appear as "the same call may be made again": every `Post` may be a retry, with the same or a changed payload.
- **Keys.** Only keyed posts are modelled: a call without a key gets a fresh uuid key and has no retry protection by design.
- **Messages.**
  - The modelled posts are the agent posts the cursor covers (`agent_post:` and `personal_agent` prefixes).
  - Interactive answers matter only for the closed check and the away-reply unread count.
- **Injection.** The injection snapshot and the cursor consume are one step. The code consumes after the stdin write; a failed write only re-injects, it never skips.
- **Not modelled:**
  - topic creation also ensuring the main conversation (`EnsureRead`/`EnsureInsert` model ensure-main concurrency);
  - rename, which changes only the title;
  - segment renewal and the attach re-check, which change no state a property reads.
- **Archive, restore, delete.**
  - Topic archive = close and restore = reopen (`app/api/chat.py`).
  - Delete and bulk-archive skip agent threads in SQL, so no action removes a thread (`ThreadsKept`).
- **Personal-agent delivery.** One agent message covers one mention whose D5 notice is open. It goes into p's main conversation with `a`, or into the inbox while `agent_conversations` is off and no target is persisted.

## Switches

The main configs model PR #4731 as merged:

- the producer is the open `agent_runs` row or the executing turn;
- the user-message insert locks the topic row and re-checks closed, so it serializes with close;
- topic count and insert run under the per-(person, agent) advisory lock;
- agent posts take `created_at` from `clock_timestamp()` under the row lock;
- a delegated child posts into the caller's conversation with the delegate.

Each constant below switches one of those back, or turns on a limit the code still has:

| Constant | Value in the main configs | Other value |
|---|---|---|
| `Producer` | `"executing"` | `"latest"`: the newest persisted user turn (before 909dc23c08) |
| `Admission` | `"locked"` | `"split"`: the open check outside any lock, the persist later with no re-check (before 909dc23c08) |
| `CreateLock` | `TRUE` | `FALSE`: count-then-insert without the advisory lock |
| `MaxSkew` | `0` | `> 0`: app-clock `created_at` lands before already committed posts (before abf4b10d2c) |
| `MainIndex` | `TRUE` | `FALSE`: no partial unique index on main conversations |
| `Identity` | `"caller"` | `"owner"`: a delegated child posts as the agent's owner |
| `NoticeAtomic` | `TRUE` | `FALSE`: the D5 notice is read at the gate, not claimed in the delivery transaction |
| `FingerprintCheck` | `TRUE` | `FALSE`: a receipt hit with a changed payload is replayed instead of refused |
| `PAGate` | `"before_tx"` (the code) | `"in_tx"`: kept as a switch only; the in-transaction re-check was reverted in 106067c76e (it deadlocked the pool and shares no lock with a revocation) |
| `RunnerLag` | `FALSE` | `TRUE` (the code): the runner starts a queued turn before the gateway processed the previous turn's `done` frame |

## Properties

Invariants:

- `OneMainPerPair`
- `OpenTopicsWithinLimit`
- `NoAppendToClosed`
- `AtMostOnePostPerOperation`
- `ChangedPayloadRefused`: also over accepted changed replays
- `NoSwallowedPost`: a replay answers only the producer that made the post
- `RateLimitHeld`
- `NoSkippedPost`
- `ReadNotAheadOfPosts`
- `UnreadIffUnseen`
- `MentionExactlyOnce`
- `PostsIntoProducerPair`
- `PADeliveryIntoOwnMain`
- `NoTurnAfterRevocation`
- `NoTopicTurnWhenSwitchOff`
- `NoPADeliveryAfterRevocation` and `NoPADeliveryWhenSwitchOff`: checked clean in `__unread`, where nothing changes between the gate and the write

Temporal properties:

- `SeqMonotonic`
- `ThreadsKept`

## Configs

Checked clean:

- `AgentConversations`: the main conversation with `a` exists. Two concurrent topic creates against a limit of one, close and reopen, two interactive sends, three posting-tool calls (to main, a topic or a new topic) from a running turn or the delegated child, and one switch flip or revocation.
- `AgentConversations__delivery`: personal-agent delivery as built. Two deliverers (a redelivery) claim the target at claim time and write the post, the outbox claim and the D5 notice claim in one transaction, racing the D5 fallback. Two concurrent ensure-main calls, one interactive send, and one switch flip or revocation.
- `AgentConversations__unread`: unread and the post cursor. The delegated child's posts, personal-agent delivery and its fallback, away replies (counted in their own transaction after the answer), mark-read with any client-observed seq, and two sends injecting one post each. No switch changes.
- `AgentConversations__slow` (weekly): the main config with three interactive sends.

Fixed races, kept as EXPECT documentation:

- `__pre_fix_producer` (`AtMostOnePostPerOperation`): two sends into one topic. The first turn posts, the person queues a second message, and the first turn's retry posts again.
- `__pre_fix_rate` (`RateLimitHeld`): the same identity mix-up gives the running turn a fresh allowance.
- `__pre_fix_admission` (`NoAppendToClosed`): a send checks the topic open, close sees no turn, and the send persists into the closed topic.
- `__pre_fix_count` (`OpenTopicsWithinLimit`): two concurrent creates both see room for one topic.
- `__pre_fix_clock` (`NoSkippedPost`): a post stamped before an already consumed post is never injected.

Other switch variants:

- `__no_unique_index` (`OneMainPerPair`)
- `__owner_identity` (`PostsIntoProducerPair`)
- `__notice_split` (`MentionExactlyOnce`)
- `__no_fingerprint` (`ChangedPayloadRefused`): the delegated child posts twice under one key with a changed payload.

Accepted or known limits of the code:

- `__pa_gate_toctou` (`NoPADeliveryAfterRevocation`) and `__pa_gate_switch` (`NoPADeliveryWhenSwitchOff`): `delivery.py::_gate` and `still_bound` run just before the delivery transaction. A revocation or a switch-off in between lets one message through, as `PersonalAgent__revoke_toctou` and `PersonalAgent__switch_toctou`.
- `__runner_lag` (`NoSwallowedPost`) and `__runner_lag_dup` (`AtMostOnePostPerOperation`): while the gateway has not yet popped the finished turn, `executing_turn_id` names it.
  - A keyed post from the new turn replays the old turn's receipt.
  - If the old turn did not use that key, the post is recorded under the old identity and posts again on a retry after the gateway catches up.
