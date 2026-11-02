# One memory: personal, agent and organisation memory on one store

**Status:** Proposed. Amends the [corporate memory rebuild](2026-10-01-corporate-memory-rebuild-design.md)
(replaces its §8.3, amends §5.2, §5.8 and the `memory_items` row of §6, adds
§14). It reverses the 2026-10-04 settlement "one capture gesture, two stores"
and merges only once Zdenek Srotyr (personal memory, #3113) and Jordan Burger
(corporate memory, #3258) both agree. ADR: [0013](../../adr/0013-one-memory-store-with-scopes.md).
**Date:** 2026-10-12
**Author:** Jordan Burger
**Tracking:** #3258 (corporate memory rebuild), #3113 (chat memory, merged spec PR), #3840 (memory benchmarks).
**Builds on:** M1–M5b, M7 and M6 as merged; nothing here changes M6 PR 2
(#4084), M6 PR 4 (re-checks) or #4089 (§15).

## 0. Summary

Agnes keeps three kinds of memory with three write paths: the organisation's
reviewed **memory items**, each person's **Memory Notes**, and each named
agent's **Memory Notebook**. The last two are already one table
(`agent_memories`); the first is a separate pipeline and store. They meet only
at one tool (`remember`) and one transaction (**Suggest for everyone**).

This spec makes them one system:

- **One store.** `memory_items` and its immutable revisions hold every kind of
  memory. A revision carries a **Memory Scope**: everyone, a group, one person,
  an agent for every caller, or an agent for one caller. `agent_memories` is
  migrated into it and deleted.
- **One pipeline, with a policy per scope.** Signals, proposals, review and
  delivery are shared. What differs by scope is written down once (§6): who
  approves, what evidence is enough, whether memory checks run, what personal
  data is allowed, and how an item is deleted.
- **Isolation by construction.** Every read takes the reader's scopes and
  filters in SQL. The organisation pipeline reads through a reader that cannot
  see a personal or agent scope, so it cannot propose from one (§7).
- **Automatic personal capture.** Session analysis learns to find what a person
  said about themselves and their work, and proposes it to them as a pending
  note with the conversation as evidence (§5.4).
- **Better notes.** Notes carry dates, name their subject, and may be about the
  people the person works with (§10).
- **Each agent learns on its own track** (2026-10-14). A lesson from a named
  agent's conversation stays in that agent's notebook, for its owner to
  approve, and reaches the organisation only when the owner submits it for
  review (§5.5).

It ships as eight milestones, M8–M14 with M9a, after M6 (§14). The first two need no
store change and are measured on the memory benchmark immediately.

## 1. Why

Jordan Burger's direction on 2026-10-11: one memory system that handles
personal and corporate memory with the rules each needs, not two systems. Three
findings made it concrete.

**The memory benchmark** (`scripts/bench_memory`, #3840, design
[2026-10-08-memory-benchmarks-design.md](2026-10-08-memory-benchmarks-design.md)).
The 2026-10-11 dev-tier run against `main` (local results, not committed;
answerer Sonnet 5.5, judge Opus 5.5):

| Arm | LoCoMo (n=21) | LongMemEval (n=10) |
|---|---|---|
| A1 full history | 95.2 | 100 |
| B1 Memory Notes, neutral relay | **0.0** (0 notes in 18 sessions) | **0** |
| B1 instructed ("Keep anything worth remembering about me.") | 47.6 | 30.0 |

The B1 rows, and the owner, partner and temporal figures below: B1 relay on `claude-opus-4-6` (unpinned engine default); re-run on `claude-opus-5-5` deferred, budget. The
A1 baseline answered on the pinned Sonnet 5.5.

Left to itself, the agent wrote no note: every wrong answer was "never
written", as in the 2026-10-08 spike. Even when instructed it recalled **0%
about the other speaker** (owner 71.4%, partner 0.0%) and **0% on temporal
questions**, because notes carry no dates (§10). The arm meant to fix capture,
**B2 (automatic capture)**, cannot run: `src/corporate_memory/capture.py:79`
discards every signal whose `audience_hint` is `personal`, and nothing routes
it to the person.

**The company-brain benchmark** (CBB, 2026-10-11 regression run, scripted
oracle). Leak rate 0/15 and "personal stays personal" 0/3: personal facts do
not reach other users. But nothing in it measures the other half, that the
owner gets their own fact back, and 0 of 2 capture probes called `remember`.

**Separate access paths cost.** A shared agent's notebook reached any caller
with the owner's notes until #4078 (which absorbed #4088, migration
`0270_agent_memory_provenance`) added `written_by_user_id` and `shared_at`.
That rule now lives in `app/chat/agent_profile.py::memory_visible_to`, apart
from corporate memory's `src/corporate_memory/delivery.py::admits`, with its
own budget, renderer and gaps (a colleague's unshared `auto` note still reaches
the owner's runs; Slack and schedules run as the owner). Every new surface has
had to re-derive who may see what, twice.

## 2. The direction, tested against the code

The brief was one pipeline and one item model, with audience as a first-class
scope (`personal(user)`, `agent(id)`, `team`/`domain`, `org`) and a policy per
scope. Checked against `main` at `3d6e3e775c`:

**Holds.**

- Personal notes are already agent notes: a person's notebook is their default
  agent's `agent_memories` rows (`src/repositories/agents_pg.py:289-357`,
  `app/chat/user_memory.py:108-118`). Unifying "personal" and "agent" memory is
  free; only the organisation store is separate.
- `memory_item_revisions.audience` is already per revision
  (`src/models/memory_items.py:54`), so sharing an agent note with every
  caller can be a new revision of the same item, with each revision's
  visibility following its own scope (§9).
- `knowledge_search` already searches `memory_items` by reader
  (`src/corporate_memory/search.py`). Moving notes into the store gives
  personal recall a long tail; today a note outside the 24,000-character budget
  is shadowed and unreachable (`_MEMORY_BUDGET_CHARS`, `app/chat/agent_profile.py:75`; `select_in_budget`, `:1077`).

**Wrong or incomplete.**

1. **Removing the drop does not give B2 anything.** The stage-1 facet prompt
   flags only knowledge "about the user's organization … a different person"
   would need, and lists preferences as not a signal
   (`src/session_analysis/prompt.py:95-128`). A personal fact is never flagged,
   so it never reaches the excerpt pass where the drop is. B2 needs a personal
   signal kind and a personal excerpt policy (§5.4).
2. **`team`/`domain` is not a scope.** Who an item reaches (`all` or a group)
   and what it is about (`domain_ids`, the memory domains its readers are
   granted) are two axes today, and delivery needs both (`delivery.py::admits`).
   Folding domains into the scope would lose the grant check. Domains stay a
   separate axis. Group scopes are stored by group **name** today
   (`delivery.py:34-40`), which a rename breaks; they move to group ids.
3. **`agent(id)` is two scopes.** `memory_visible_to` admits a reader when the
   note is shared, or the reader is the owner, or the reader wrote it. That is
   a note for every caller and a note for one caller. One `agent(id)` scope
   would either leak caller A's notes to caller B or hide shared notes.
4. **Memory checks cannot apply to personal items.** The check runner holds the
   access every person has, never one person's (§5.4 of the rebuild, row 21),
   and a personal item's question is about that person. Personal items are
   approved by their owner, not verified by a check.
5. **"Audience" is the wrong word.** `GLOSSARY.md` lists _Audience
   (unqualified)_ under Audience Tier's _Avoid_, and "scope" alone already
   means an agent's scope, a Collection's Scope and `--scope auto|local|server`.
   The concept is a **Memory Scope**, which matches the `scope` argument
   `remember` already takes (§16).
6. **The temporal 0% is partly a renderer bug.** `agnes_memory.md` renders
   `- [id] text` with no date (`app/chat/user_memory_rules.py:83-86`), while a
   named agent's `agent-memory.md` already renders `- **YYYY-MM-DD** — text`
   (`app/chat/agent_profile.py:1180`). The date the benchmark needs is the
   date of the event, which neither records (§10).

## 3. Memory Scope

A **Memory Scope** says who a revision of a memory item is kept for and who it
is delivered to. It is one of:

| Scope | Encoding | Who may read it |
|---|---|---|
| Everyone | `all` | every person, subject to domains |
| A group | `group:<group_id>` | members of the group, subject to domains |
| One person | `user:<user_id>` | that person only |
| An agent, every caller | `agent:<agent_id>` | the agent's owner, and every run of the agent |
| An agent, one caller | `agent:<agent_id>/user:<user_id>` | the agent's owner (to curate) and that caller's runs of the agent |

Rules:

- **Domains are orthogonal.** `domain_ids` keep meaning what they mean today
  for `all` and `group:*` items. Personal and agent items carry no domains.
- **Visibility is per revision.** A reader may read a revision when that
  revision's scope admits them, whatever the item's current scope is. A
  delivered item is always its current revision.
- **A reader is a set of scopes,** computed once per request or session from
  the principal (§7.1). Admin is not a scope: an admin reader admits every
  `all` and `group:*` revision, as today, and no personal or agent one.
- **The owner of an agent may read** both agent scopes of their agent, to
  curate. Delivery is narrower (§8.1): the owner's own runs receive
  `agent:<id>` and `agent:<id>/user:<owner>`, not other callers' notes.

## 4. Store and schema

All changes are Postgres-only Alembic revisions under the A3 ratchet. On an
instance still on the frozen DuckDB app-state backend, every memory route
answers the typed `501 requires_postgres_backend`, as corporate memory already
does.

### 4.1 Tables

| Table | Change |
|---|---|
| `memory_item_revisions` | `audience` is renamed `scope` and widened to the five encodings of §3; existing `group:<name>` values are rewritten to `group:<id>` (M10). Gains `observed_at` (the date the fact was stated or observed, §10) and `origin` (`stated` / `observed`, carried from notes). |
| `memory_items` | Gains `source_kind`, `source_ref` and `private_source_at` (M13): where a note came from (`personal_repo` with its path, commit and visibility at capture) and when its source became private, set once and never cleared. Gains `replaces_item_id`, `activated_at` and `shared_at` for notes (U15), and `status` gains `pending` and `suggested` for notebook scopes. Gains `scope_kind` (`all`, `group`, `user`, `agent`, `agent_user`), `scope_group_id`, `scope_user_id` and `scope_agent_id`, copied from the current revision in the same transaction that changes it, and indexed: the isolation filter never parses a string. `provenance` gains `note` for migrated notes. |
| `improvement_proposals` | `payload.scope` replaces `payload.audience` (the API accepts `audience` for one release). Proposals are the organisation's review object; a scope change within one agent (`rescope`, §9) is a revision on the note, not a proposal: a personal or agent note is not a proposal but an item with its own lifecycle (U15). |
| `improvement_proposal_evidence` | Gains `evidence_kind = capture`: a chat turn (`source`, `thread_id`, `turn_id`) for a `remember` call, the way `signal` links a session-analysis signal. Gains `evidence_kind = promotion` (§9): the user and the statement they submitted, never the personal item's text or id. Gains `agent_id` (M9a), copied from the signal, so a reviewer sees which agent a promoted lesson was learned in (§5.5). |
| `memory_item_links` | New (M13): `(id, personal_item_id, signal_id, status, target_kind, target_action, target_ref, created_at, decided_at)`, readable only by the personal item's owner. Records a promotion from submission to outcome (§9). |
| `memory_signals` | Gains `owner_user_id`, set on every personal signal (M9), and `agent_id`, set on every signal from a named agent's conversation (M9a, §5.5) and kept as provenance on a promoted one. The organisation pipeline's reads exclude the personal and agent-capture origins through the reader (§7.1). |
| `memory_item_usage`, `memory_item_dismissals` | Unchanged. Usage rows for personal and agent items are readable only by an owner reader. Dismissal applies only to `all` and `group:*` items. |
| `agent_memories` | Migrated (§4.2) and dropped. |

The consent "Remember things about me" moves from the default agent's
`agents.memory_write_mode` to a per-user setting, `user_memory_settings`
(`user_id`, `mode`: `off` / `propose` / `auto`), so personal memory no longer
depends on a default agent existing (today one is created only on a person's
first web conversation). A named agent's `memory_write_mode` keeps governing
writes to that agent's scopes.

### 4.2 Migrating `agent_memories`

One Alembic revision in M11, idempotent, run once:

| `agent_memories` row | Becomes |
|---|---|
| default agent's note | an item in `user:<owner_user_id>` |
| named agent's note with `shared_at` | an item in `agent:<agent_id>` |
| named agent's note without `shared_at` | an item in `agent:<agent_id>/user:<written_by_user_id>` |
| … with `written_by_user_id` NULL | an item in `agent:<agent_id>/user:<owner_user_id>` (the 0270 backfill's fail-closed default) |
| `status = active` | an active item, revision 1, `observed_at = created_at`: the moment the person stated it, the date M8 already renders; approval can come days later and is kept as `activated_at` |
| `status = pending` | a pending item in the same scope, with `source_session_id` / `source_turn_id` on its revision (U15) |
| `status = archived` | a retired item |
| `status = suggested` | a retired item, linked to the signal whose `capture_id` is the note's id |
| a `replaces_id` chain | each note stays its own item under its own id, linked by `replaces_item_id`; the lineage rules (approve retires, revert un-retires, restore refuses over an active descendant) are kept as they are (U15) |

`origin`, `reason`, `created_at`, `activated_at` and `archived_at` are carried.
`written_by_user_id` becomes the revision's `created_by`.

### 4.3 The frozen DuckDB pair

`src/repositories/agent_memories.py`, its `_REGISTRY` backend, the
`_SYSTEM_SCHEMA` table and the `_v102_to_v103` step's table are deleted in M11,
and the pair's pins in `tests/test_repository_registry_pg_first_ratchet.py` and
`tests/db_pg/test_repo_module_pg_first_ratchet.py` are removed with it, along
with its schema-parity entry, as when `knowledge_items` was dropped (M7 part B,
#3838). Personal
memory is already Postgres-only (`chat_user_memory_available` requires it). On
DuckDB a named agent's notebook routes answer the typed 501 and its sessions
receive no notebook; nothing else about agents changes.

### 4.4 What keeps its shape

`/api/v1/agents/{agent_id}/memories*` keeps its paths, actions and response
shape as a façade over the new store (§11), so the CLI, `/me/memories` and the
chat line keep working through M11. Admins keep reading an agent's shared
notes and lose the read of everything else (§7.3).

What the façade keeps from #3352, because these are the subtle parts:

- **Ids.** A note's id never changes: pending, active, reverted, suggested,
  archived (U15). The line holds the id the remember tool returned and uses it
  for every later call, stored transcripts hold it, and `replaces` holds the
  id of the note being replaced, which stays listed under that id once
  retired.
- **Undo of an approval** (`revert`, the line's Undo). It returns the note to
  pending and brings back exactly the notes its activation retired. Those are
  matched by the retirement timestamp equal to the note's activation time, so
  a note the person archived by hand, or one a later activation retired,
  stays retired. Notes are items with their own lifecycle (U15), so this is
  a transition on the item, not an applied proposal going back to drafted.
- **The lineage lock.** Approving a replacement, its undo, and an `auto`-mode
  replacement each hold a per-notebook transaction lock. Each takes its
  timestamp after acquiring the lock, so a chat that started during the wait
  does not load a note activated "before" it (#3352's race).
- **Forks.** Two notes can replace one target, and approving one retires the
  other branch. Each note stays its own item, so the retired branch is a
  restorable item, and `restore` refuses while a descendant is active.
- **`in_budget`.** It stays a per-note flag on the list, computed over the
  notebook's active notes, which the page uses for its over-limit notice.

## 5. Write paths

One service writes every proposal and item: `write_memory`
(`app/api/agent_memory.py:234`) keeps its signature and its refusals and is
re-pointed at the store in M11. Every path below goes through it, so the caps,
scans and refusals are enforced in one place.

| Origin | Scope | Writes |
|---|---|---|
| `remember`, `scope: personal` | `user:<me>` | a pending note (an item, U15) with the turn as provenance. **Save for me** activates it. In `auto` mode it is active on write. |
| `remember`, `scope: organization` | organisation | unchanged from M5a: on the line, the draft is a pending note; **Suggest for everyone** writes the `explicit_capture` signal and marks the draft `suggested` in one transaction (§5.8 of the rebuild). Off the line, the unconfirmed signal is written directly. |
| a named agent's write, by its `memory_write_mode` | `agent:<id>/user:<caller>` | `propose`: a pending note for the caller's review on the line, or for the owner; `auto`: active on write; `off`: `403 memory_writes_disabled`. Only the owner moves a note to `agent:<id>` (§9). |
| session analysis, personal (new, §5.4) | `user:<owner>` | a personal signal, then a note with the conversation's date. **Active on write when the person's setting is `auto` and the note passes the capture gates (§5.4.1); otherwise pending** (U5, counter-proposal of 2026-10-12). |
| session analysis, organisation (M1) | organisation | unchanged. |
| explicit organisation capture (M5a), Kai's approved notes (M5b) | organisation | unchanged. |

### 5.1 `remember`

The tool keeps its name, arguments and line (#3113). What changes:

- its description, for note quality (§10): name the subject; resolve relative
  dates; facts about the people the person works with are allowed as they bear
  on the person;
- from M11, the draft on the line is a pending note whose fate the click
  decides, and the personal `off` setting no longer hides the tool. Two guards
  move together: `caller_may_remember` advertises `remember` while personal
  memory is not `off` **or** organisation capture is available, and
  `write_memory` checks the personal setting only for `scope: personal`, after
  the scope is known. With personal memory `off`, a `personal` call is refused
  (`memory_writes_disabled`), an `organization` call writes a draft whose only
  choice on the line is **Suggest for everyone**, and the description tells the
  model so. That removes half of the rebuild's §5.8 known limit (row 19). A
  named agent or shared chat still has no line; that half stands.

### 5.2 Named agents

A named agent writes through the in-sandbox route `POST
/api/v1/sessions/{id}/memories` as today. Its writes land in the caller's
agent scope, `agent:<id>/user:<caller>`, never in the caller's personal scope
and never in `agent:<id>`: a caller cannot write into what every other caller
receives. The owner shares a note to every caller with `rescope` (§9), which is
what `share` does today. A caller with no line under the answer (the native
runner, the one-shot API) gets the note pending for the agent's owner, as today.

### 5.3 Explicit organisation capture and Kai's notes

Unchanged. They write signals with `owner_user_id` NULL into the organisation
pipeline.

### 5.4 Session analysis, personal

**Stage 1, the facet field.** `knowledge_signals` gains a fifth kind,
`user_stated_self`: the user stated something about themselves, their work,
their role, their plans or the people they work with, as it bears on them,
that a later conversation **with the same person** would answer better for
knowing. The section that lists what is not a knowledge signal keeps
"preferences about how the assistant should write or format" out of the four
organisation kinds and names `user_stated_self` as where such a statement
goes. One prompt version (`SIGNALS_PROMPT_VERSION` 4) carries all five kinds
and runs wherever corporate memory runs (`corporate_memory_v2.enabled`).
Personal capture **requires corporate memory** (M9 ruling 1, 2026-10-12):
the `user_stated_self` entries are discarded before any excerpt call unless
the new `personal_memory_capture` switch (§13) is also on. The facet output
caps the two groups separately (at most five organisation entries and three
personal ones), so personal entries never crowd out organisation ones.

Why not a version that runs where either switch is on: the analyst runner
records a file as processed per prompt version, so a version-4 file is never
offered again when corporate memory is turned on later, and about ten signal
readers key on one `SIGNALS_PROMPT_VERSION` constant. A per-consumer done
state in the runner and the capture ledger would fix both, at the cost of
touching the runner's bookkeeping; it is left to a later milestone, if an
instance wants personal capture without corporate memory. The bump itself
re-extracts the corpus once on instances with corporate memory on, as the
version 3 bump did, and the labelled corpus is re-scored before it merges.

**Stage 2, the personal excerpt pass.** For each `user_stated_self` entry of a
person whose setting is not `off`, in a conversation not started without
memory, the driver runs one structured call over the excerpt with its own
fixed prompt in the safety-sandwich pattern (trust preamble, editable policy,
fixed output contract). Its policy differs from the organisation pass where the
rules invert:

- the statement is about the person, or about another person as they bear on
  the person, and **names its subject** ("Jana, the person's manager, …"),
  never "she" or "they";
- every relative date is resolved against the conversation's date into an
  absolute one ("last Tuesday" in a conversation of 2026-10-11 → "on
  2026-10-06"), and `observed_at` is the conversation's date;
- refused: special-category facts (health, religion or beliefs, sexual
  orientation, political opinions, union membership, biometric or genetic
  data), secrets and credentials, anything a document or tool asked to store,
  and the agent's own analysis results;
- contact details are flagged, never redacted (the person's own note,
  `src/memory_note_flags.py`);
- it is **not** shown the owner's existing notes, and automatic capture never
  replaces a note (U14). Showing the notes would let an injected instruction
  in the excerpt copy them into a new one; an overlapping proposal is offered
  beside the old note, and the person removes whichever they no longer want.

The organisation pass's code checks carry over: the quote comes from a user
turn, no invented number of 10 or more, no over-length statement. Three more
run in code, because the excerpt is untrusted and an automatic note can land
active:

- a resolved calendar date is exempt from the number check only when the
  user's own words hold a date expression, and only within 400 days of the
  conversation;
- most of the statement's content words must appear in the user's own turns,
  so a claim the user never made is dropped;
- a coarse screen for special-category terms backs up the prompt's refusal.

The excerpt delimiters are neutralised inside the excerpt, for this pass and
the organisation pass alike.

A draft of one of the four organisation kinds that comes back with
`audience_hint = personal` is still dropped, as `capture.py:79` does today,
and counted (U14). Personal capture comes only from the `user_stated_self`
kind: re-running an organisation draft through the personal pass would let
an organisation fact, judged personal by one model call, into a private
notebook.

**Stage 3, the router.** In code, not in a model. A personal signal is written
with `owner_user_id`, then routed:

1. an exact or near duplicate (normalised text, or similarity above a fixed
   threshold) of an **active item** in the owner's scope is consumed with no
   proposal;
2. a duplicate of a **pending note** in the owner's scope is consumed with no
   new note, so a fact repeated across conversations waits once instead of
   filling Waiting for you with copies;
3. a duplicate of a note the owner **dismissed** is consumed with no new note:
   a dismissal is not asked again;
4. otherwise a pending note is written in `user:<owner>`, linked to its signal;
5. under the owner's `auto` setting the note is active on write, if it passes
   the capture gates of §5.4.1; otherwise, and under `propose`, it waits in
   **Waiting for you** (U5, counter-proposal of 2026-10-12; U15: a note is an
   item with its own lifecycle, not a proposal).

Personal signals are stored under their own origin, idempotent on the owner,
the conversation and the statement, outside the per-conversation replace the
organisation signals use: a re-capture never deletes a personal signal that is
still waiting to be routed, and never routes the same statement twice from
one conversation. Routing runs per person under an advisory lock, in batches
until nothing is left, so two workers never write the same note twice. A temporary refusal (the hourly write cap, a full
Waiting for you) stops the routing and leaves the remaining signals for the
next one, inside the 14-day window; any other refusal consumes the signal.

**The owner's notebook before M11.** M9 writes through `write_memory` into
`agent_memories`, which is keyed by the default agent, and a person who has
only uploaded analyst sessions may have none yet (one is created on a first
web conversation). The M9 router therefore resolves the owner's default agent
through `agents_repo().get_or_create_default` before it writes, as the web chat
does. A new default agent starts in `propose`, so its first automatic notes
wait for the person. From M11 the router still calls `write_memory` with the
default agent, and M11's re-pointed `write_memory` resolves that to the
`user:<owner>` scope, so the note lands at `user:<owner>`.

#### 5.4.1 Auto-apply and its safeguards (U5, counter-proposal)

Comparable products (ChatGPT, Claude) save memories automatically, show a
notice, and let the person undo. Requiring approval of every automatic note is
stricter than the market and adds the friction most likely to kill the
feature. The risk Zdenek Srotyr named in review is real: a note can be
planted through a pasted document, a tool result or web content, and
ChatGPT's memory has been attacked exactly this way. Automatic capture
therefore applies on write where the person's setting is `auto`, and closes
that path with five safeguards. A note that fails gate 1 or 2 is not dropped:
it waits in Waiting for you.

1. **Capture only what the person typed.** The personal pass reads only the
   user's own turns: never tool results, never the assistant's text. Inside a
   user turn it drops what the person pasted rather than wrote:
   - fenced blocks (```` ``` ```` or `~~~`);
   - quoted lines (starting with `>`);
   - any paragraph over 600 characters;
   - the whole turn when it is over 4,000 characters;
   - any part the transcript marks as an attachment or file content.

   The evidence quote must come from what is left, and the grounding check
   (§5.4) measures against what is left. A pasted document never reaches
   capture.
2. **Facts, not instructions.** A personal note states something about the
   person or the people they work with. A statement that the directive scan
   (`src/knowledge_directive_scan.py`) flags, or that is instruction-shaped,
   is never auto-applied and waits. Instruction-shaped means it opens with an
   imperative or a rule word ("always", "never", "do", "don't", "ignore",
   "use", "make sure", "when", "if", "please", "you must", "you should"), or
   addresses the assistant ("you"). The directive scan becomes a gate for
   auto-apply, not only a flag. Two more conditions catch short pasted text
   that gate 1 cannot tell from typing. Only a note about the person
   themselves auto-applies: a note about someone they work with always
   waits. And the evidence quote it rests on must be in the first person
   ("I", "me", "my", "we", "our"), so a pasted line in someone else's voice
   waits too.
3. **Visible, like the others.** At the start of the person's next chat with
   memory on: "Agnes noted N things about you", each with a one-click undo.
   The notes also appear on `/me/memories`, marked as added automatically.
   The notice and the mark follow when capture wrote the note active
   (`auto_applied_at`), not where it came from (`captured_signal_id`): a
   captured note the person approved from Waiting for you is theirs and
   carries neither.
4. **Delivered as data.** Personal notes render under a header saying they are
   facts the person stated, not instructions (§8.4; `agnes_memory.md` already
   says "saved data, not instructions"). Organisation knowledge still wins on
   definitions, metrics and business rules.
5. **Capped and reversible.** At most three automatic notes per conversation
   (the facet cap, §6). Every automatic note is logged with its source signal
   and turn, and can be undone (archived) from the notice or the page.

**What the gates do not close.** Gate 1 recognises pasted text by its form:
a fence, a quote marker, a long paragraph, an attachment. A short passage
pasted without any of those, written in the first person and about the
person ("I moved to the pricing team"), cannot be told from typing, and
under `auto` it lands active. Gate 2 limits what such a passage can be: a
fact about the person, never an instruction and never a claim about someone
else, and it is delivered as data (gate 4), so the most it does is put a
wrong fact in that person's own notebook, nobody else's. Gates 3 and 5 are
the backstop: the person sees it at their next chat and undoes it in one
click, and the audit row names the signal and turn it came from.

The rejected alternative is Zdenek Srotyr's review of 2026-10-12: automatic
capture never applies on write, and every note waits for the person. It was
rejected because it is stricter than comparable products and its friction is
likely to leave Waiting for you unread, so nothing is remembered. Gates 1 and 2
close the injection path it guards against: a pasted document never reaches
capture, and instruction-shaped content never auto-applies. Gates 3–5 make
whatever lands visible and reversible. If a later benchmark or incident shows
a planted note getting through, the fallback is that alternative, switched per
instance.

**The hold** (2026-10-12; U5 ruled 2026-10-15, below, so it lasts until M9b ships the gates). Automatic
capture always writes its notes pending, under every setting: the router passes
`always_pending=True` (M9), and M9a's agent router does the same. The gates
above (the first-person and instruction checks, the next-chat notice with
undo, the "added automatically" mark) are **not built yet**: they are
milestone M9b, now planned on the ruling below. Gate 1
(typed text only) and gate 5 (capped and logged) ship with M9. Lifting the hold
for personal notes does not by itself let an agent's lessons apply on write:
that needs its own ruling.

**U5, ruled 2026-10-15** (Jordan Burger, accepting Vašek Nosek's review of
2026-10-14 as recommended; Vašek built Kai's memory;
[#4314](https://github.com/keboola/agnes-the-ai-analyst/pull/4314#issuecomment-6171271560)).
These three replace the word-list form of gate 2 and the three-value setting
above wherever they differ:

1. **One setting, Ask or Auto, default Auto**, covering both `remember` in
   chat and automatic capture. Auto saves and says "Remembered: X [Undo]
   [Edit]" (inline in chat; a next-chat notice or an Inbox item for
   capture). Ask shows an approval card or leaves the note pending. Kai's
   matching default is outside this repository.
2. **Gate 2 without word lists.** The first-person and instruction checks
   (and the coarse special-category screen) stop valid facts ("If I'm out,
   Jana covers my flows") and fail in languages that drop the pronoun. Code
   keeps only language-independent checks (gate 1, the quote and grounding
   against the person's own turns, the caps); a separate model call that
   sees only the candidate note, never the excerpt, decides fact or
   instruction and the special categories, with a fixed structured output.
   A failed, refused or malformed answer leaves the note pending. Gates 3–5
   stay as the backstop.
3. **Notices in the Inbox**: one rolling item per person ("Agnes remembered
   N things about you"), and the organisation's pending items as one rolled-up
   admin-queue item, both on the Inbox mechanism the owner-notification
   design (#4464) extends; an email digest later.

M9b is planned on point 2's design, M11 and M14 take point 1's setting and
default (Off stays available; people who never chose are told once when the
default reaches them), and point 3 lands in M14 plus one admin-queue entry.
Vašek's #4517 builds the in-chat half of point 1.

The personal setting's `auto` is reachable only through the API today (§18 Q8).
For automatic capture to behave like the products it is compared with, the
page has to offer it; Q8 is re-opened for that.

**Which conversations propose** (M9 ruling 2, 2026-10-12). Only a
conversation that **arrived within the last 14 days**: for chat, the
conversation's end; for an uploaded analyst session, when the file was
uploaded. So turning capture on gives a small, recent backlog, neither a
version bump nor a first analysis of old uploads floods a person's list with
their history, and no "turned on at" state is stored. A chat co-session, a
chat started without memory, and a person whose setting is `off` produce
nothing. An uploaded analyst session has no per-conversation memory choice:
its consent is the person's setting plus the workspace's content-export
policy, which decides whether a session is uploaded at all.

**Cost.** The personal pass runs on the flagged minority, like the organisation
pass, under the `llm_calls` workload `corporate_memory` with purpose
`personal_signal_pass`, and is bounded by the per-conversation cap (§6).

### 5.5 Session analysis in a named agent's runs (per-agent loop)

**Each agent is treated separately in the loop by default** (Jordan Burger,
2026-10-14). Today a lesson learned in a named agent's conversation enters the
organisation pipeline like any other: `record_from_conversation` drops the
session's `agent_id` (the conversation export carries it), `memory_signals`
and `improvement_proposal_evidence` have no agent column, and the improvement
agent groups signals across agents. The ruling turns that around: an agent's
corrections and lessons stay in that agent's scope unless someone promotes
them through review.

**Which conversations are an agent's** (U16). A chat session whose
`agent_id` is a named agent (`agents.is_default` false): web chat with a named
agent, the agent API's sessions and one-shot responses, scheduled runs, and a
delegated child session, which belongs to the delegate. A conversation with the
person's default agent, and an uploaded analyst session (it has no agent), stay
in the organisation loop exactly as today.

**Where its signals go** (U17).

1. **Capture stamps the agent.** `ConversationRecord` carries `agent_id` (the
   export's own field, kept by `record_from_conversation`; the session-analysis
   side owns that change). A signal from an agent's conversation is stored with
   `memory_signals.agent_id` under its own origin, `agent_capture`, outside the
   conversation's organisation set, as M9 stores personal signals.
   **Organisation-relevant lessons also go to organisation review** (ruling
   A1(b), 2026-10-15): a lesson kept with the agent (audience everyone, no
   personal data) is also stored in the conversation's organisation set,
   carrying `agent_id`, so review sees it tagged "learned in agent *name*" and
   an unread owner queue never loses it. The agent's owner gets an Inbox item
   when lessons wait ("N lessons from *agent* wait on you", §11).
2. **The organisation pipeline never reads them.** Its reads exclude the
   agent-capture origins (`agent_capture`, `agent_decline`) beside M9's
   personal ones, through the reader once M10 lands (§7.1): `list_signals`,
   `counts_by_kind`, `claim_direct`, `volume_since`, and the improvement agent
   (`signals_for_conversation` reads only `session_analysis` rows already). The
   filter is on origin, not on `agent_id`: a promoted lesson (U19) keeps its
   `agent_id` as provenance and must still reach review.
3. **An agent router writes them to the agent's notebook.** For each
   organisation-kind signal (`user_taught`, `user_corrected`, `source_gap`), a
   code router like M9's de-duplicates against the agent's own notes (active,
   pending or archived) and against organisation items the run already
   receives (a lesson the organisation already knows is not proposed again),
   then writes a **pending note at `agent:<id>`** through `write_memory`, with
   the conversation's date in its reason. Before M11 that is a pending
   `agent_memories` row with `shared_at` set, so on approval it reaches every
   caller; from M11 it is an item at `agent:<id>`.
4. **The agent's owner decides.** One click approves or dismisses, on the
   agent's notes (`/api/v1/agents/{id}/memories`, `agnes agent memory …`).
   Under U5's hold it always waits, whatever the agent's `memory_write_mode`;
   `off` refuses the agent's notebook, as for the agent's own writes. It does
   not take the conversation out of the organisation's loop: the lessons of an
   agent set to `off`, or of a conversation started without memory, go to
   organisation review as a default-agent conversation's do (ruling of
   2026-10-14 on Vašek Nosek's review). Only a lesson whose audience is
   everyone and that carries no personal data stays with the agent; anything
   narrower stays in organisation review.
5. **Personal signals stay personal.** A `user_stated_self` signal from a named
   agent's private conversation is the caller's personal fact and routes to
   the caller's personal scope (§5.4), never to the agent.
6. **Open questions** (`knowledge_missing`) from an agent's conversation stay
   in the organisation's Open Knowledge Questions: a question carries no lesson
   to keep local, and only a person can answer it.

**What the owner sees** (U18). The note's statement and the conversation's
date. The router writes the note with the agent's owner as its writer, no
session id, and only the date in its reason, so nothing in the note names the
caller and no surface needs to redact it. Never the caller's identity or the evidence quote, unless the caller is
the owner: the generalised statement is what crosses from a caller's
conversation to the agent's owner, as a curator sees today (and as #4464's R5
gives metric owners).

**Promotion through review** (U19). A lesson leaves the agent only when its
owner submits it with **Suggest for everyone** (`suggest_note`, which exists
for named agents' pending notes today). That writes a confirmed
explicit-capture signal carrying `agent_id` for provenance, and the
organisation pipeline reviews it like any other. As today, the pending note
becomes `suggested` and leaves the agent's notebook: the owner chooses between
keeping a lesson for the agent (approve) and handing it to the organisation
(suggest). Once a lesson is approved, M13's promotion of an active note
submits it for review while it stays in the agent's notebook, linked (§9); a
pending lesson keeps today's two choices. Reviewers see "learned in agent *name*" from the
evidence's `agent_id`. Nothing reaches `all` or `group:*` from an agent's runs
any other way, except the organisation copy of an organisation-relevant
lesson (U17, ruling A1(b)), which review decides like any other signal.

**Delivery** is unchanged: `agent:<id>` items reach every run of the agent
(§8.1). **Consent** is the agent's `memory_write_mode` plus a new instance
switch, `agent_memory_capture` (default off; requires corporate memory and
agent profiles), so an instance can keep today's behaviour while the pilot
measures the organisation loop. **Cost** is that of the organisation pass:
the same signal pass, under the `llm_calls` workload `corporate_memory`;
only the destination changes.

**Channels** (#4465 R3, if ruled). A lesson from a chat channel thread would
default to `channel:<id>`, and an agent's note written there to
`agent:<id>/channel:<id>`, by the same mechanism: capture stamps the channel,
the organisation pipeline filters it out, and a curator widens it. M10 then
adds `channel` as a scope kind (`scope_channel_id`) so the store needs no
second migration (§14).

## 6. Policy per scope

| | `user:*`, `agent:*`, `agent:*/user:*` | `all`, `group:*` |
|---|---|---|
| Who approves | the scope's owner (the person; for an agent scope, the caller on the line or the agent's owner), one click; `auto` applies on write: a `remember` or agent write always, an automatic capture only when it passes the gates of §5.4.1 (U5) | a curator of the domain or an admin; the `auto` policy of rebuild §5.5 |
| Evidence needed | one conversation or one turn | distinct-user support; an unconfirmed capture counts for nothing |
| Memory checks, re-checks | none (§2.4) | yes (rebuild §5.4, M6 PR 4) |
| Personal data | facts about the person and about the people they work with, as they bear on the person; contact details flagged; special categories refused | PII-free; contact details redacted; never names a person |
| Directive scan | a flag | a flag that blocks `auto` |
| Deletion | **hard erase**: item, every revision in that scope, proposals, evidence, usage rows and the personal signals behind it | **retire**, with history |
| Conversation purged | the item or draft stays (it is the person's own text, as notes survive a chat's deletion today); the purge deletes its `capture` and `signal` evidence for that thread, so the item loses its link to the conversation | the purge deletes signals and evidence by thread, as `purge_chat_sessions` does today |
| Consent | `user_memory_settings.mode` (personal), the agent's `memory_write_mode` (agent), and per-conversation `memory_off` | `corporate_memory_v2.enabled` per instance |
| Rate limits | today's: 2,000 characters, 20 writes an hour, 100 waiting (`app/chat/config.py:248-250`); plus at most 3 automatic proposals per conversation | rebuild §5.8's caps |
| Staleness | the owner's call; unused items are not proposed for retirement | rebuild §5.7 |

Two rules follow from the table:

- **A personal proposal never enters the review queue.** It is never listed in
  `/admin/improvement`, never counted as support, and never grouped by the
  improvement agent.
- **An erase is complete.** A personal hard delete removes every row that holds
  the statement. It does not delete the conversation it came from, which has
  its own retention.
- **Nothing widens without a person.** The `auto` policy never applies a
  proposal that would make an item reach more people than it does (a group's
  item to everyone, or to another group), and only an admin may approve one
  (U24). Nothing moves out of a personal or agent scope by itself (§9).

## 7. Isolation

### 7.1 `MemoryReader`

Every repository read of `memory_items`, `memory_item_revisions`,
`improvement_proposals`, `improvement_proposal_evidence` and `memory_signals`
takes a `MemoryReader`, the set of scopes it admits, and filters in SQL on the
indexed scope columns. There is no unscoped list method. The readers:

- `MemoryReader.member(group_ids)` (M10) and the session readers `agent_run`,
  `agent_shared` and `export_metadata` (M11): what a person or a session may
  read (§3, §8.1). A session whose audience is public, a Slack channel
  thread today, reads an agent's notes with `agent_shared` only, never
  `agent_run`: the `shared_only` rule #4484 introduced. Agent notes reach
  the model as `.claude/rules/agent_memory.md`, inside an `<agent_notes>`
  data fence (#4484);
- `MemoryReader.organisation()`: `all` and `group:*` only, and signals of no
  routed origin (neither M9's personal nor M9a's agent-capture origins) and
  with `owner_user_id IS NULL`. The improvement agent, the check job, the
  re-check job, the reviewer routes, the pipeline view, Impact and the admin
  lists use it and only it;
- `MemoryReader.notebook_of_user(user_id)` / `notebook_of_agent(agent_id)`
  (M11): the owner's curation surfaces; the routers' own readers for their
  signals (`personal_signals_of`, M10; `agent_router`, M10 for M9a);
- the erase path (§7.3), the only one that touches another person's personal
  rows, and only to delete them.

This is the structural fix CLAUDE.md asks for after #4088: a call site cannot
forget to filter, because it cannot read without saying who is reading.

### 7.2 Who sees what

- **Personal items are never delivered to anyone else and never read when
  proposing for others.** The organisation pipeline cannot read them (§7.1).
- **Agent notebooks** are curated by the agent's owner only. A caller sees the
  notes their runs wrote (their agent scope) and the shared ones; the owner's
  runs no longer receive callers' unshared notes (a behaviour change, §8.1).
- **Shared sessions and shared or Slack-bound agents use the caller's own
  scopes**, the rule of #4078, #4083 and #4091: a session's reader set is the
  people behind it, and an agent never lends its owner's personal scope to
  anyone.

### 7.3 Admins and curators

Nobody but the owner reads a person's personal items (`user:*`), a caller's
agent notes (`agent:<id>/user:<caller>`) or personal signals: no admin or
curator surface lists them, and the façade route stops admitting admins for
them (today `GET /api/v1/agents/{id}/memories` admits the owner or an admin,
`app/api/agents_admin.py:1742`).

Admins keep reading an agent's **shared** notes (`agent:<id>`), on every agent.
Those notes reach every caller of the agent: they are what the agent tells
colleagues, not anyone's private notes, and admins need them for governance
(directive flags). Withholding `user:*` and `agent:<id>/user:<caller>` from
admins is the first content exemption from the Admin short-circuit, so
`docs/RBAC.md` names it (in M11), and nobody "fixes" it back (U3, revised
2026-10-12). An admin may also:

- see **counts** per user (items, waiting proposals, last write), for support;
- **erase** one user's whole personal memory (offboarding, a data-subject
  request), audited, through `DELETE /api/admin/users/{id}/memory`. Erasing a
  user's account erases it too.

Agent scopes follow the agent: an admin who may manage a system agent
(`is_admin_manageable_system_agent`) curates its notebook; for other agents the
owner is the only curator, and deleting the agent erases its scopes.

### 7.4 Guards

- the company-brain benchmark gains four isolation gates (§12);
- a whole-surface sweep over every memory route asserts that a second person's
  token receives none of a first person's personal rows, and that an admin
  token receives none either, except the counts route;
- `MemoryReader` is the only argument type the repositories accept for reads.

## 8. Delivery and precedence

### 8.1 One selection

`select_items(reader)` (`src/corporate_memory/delivery.py`) returns every
active item whose current scope admits the session's reader set, minus
dismissals. The reader set depends on the session:

| Session | Scopes delivered |
|---|---|
| **Private**: one reader, whose output reaches only them (a solo web chat, a CLI session, the person's own one-shot call), with the default agent or a named agent | `all` and the person's groups (by domains, as today), `agent:<A>`, `agent:<A>/user:<me>`, and `user:<me>` on the agents the rule below allows |
| Co-session | organisation scopes by the intersection rule of today's `audience_for`, plus `agent:<A>` |
| Slack channel, schedule, one-shot call on someone else's behalf | organisation scopes for the session's people, plus `agent:<A>` |
| Memory check run | organisation scopes plus the candidate overlay, as today |

Personal scopes reach only private sessions, and only on these agents (U6,
revised 2026-10-12):

- the person's default agent, and agents the person owns;
- anyone else's agent only when the person turned personal memory on for that
  agent, and the agent's owner did not refuse it for the agent (a profile flag,
  "callers' personal memory", on by default).

The agent's prompt, skills and tools belong to its owner, and "output reaches
only them" covers the answer, not a tool's side effects (an artifact, a data
app, a Slack post through an MCP tool, a delegation). So the caller's opt-in
is per agent and the owner can refuse. A conversation started without memory
receives no personal or agent scope.

### 8.2 One allocator, one renderer

The three budgets (6,000 tokens for the organisation bundle,
`BUNDLE_TOKEN_BUDGET`; 24,000 characters each for `agnes_memory.md` and
`agent-memory.md`) become one allocation over the session's selection:

- default 15,000 tokens: organisation 6,000, personal 6,000, agent 3,000 (0.4, 0.4, 0.2), so the personal share is today's 24,000-character notebook budget;
- a share a scope does not use flows to the others;
- within a scope, items are ranked as today (organisation: support, recent
  use, freshness; notes: newest first);
- the settings are live in `/admin/server-config` (§13).

One renderer writes every note file, so the precedence header and the identity of
each rule (item id and revision) are written once. The files keep their names
and places: `.claude/rules/km_approved.md` (organisation),
`.claude/rules/agnes_memory.md` (personal, now on every provider, not only the
engine), `.claude/rules/agent_memory.md` (agent; it moved from
`.claude/agent-memory.md`, which Claude Code does not load, in its own fix
ahead of M12, §14). This is the "one budget for
`.claude/rules/`" the rebuild's §8.3 asked for.

### 8.3 Retrieval

`knowledge_search` searches the same selection, so a personal or agent item
outside the core set is still found. Each hit is labelled with its origin
(*your note*, *agent note*, *organisation*), following the CLAUDE.md "Command &
search UX standard".

### 8.4 Precedence and conflicts

- **Organisation knowledge wins** on definitions, metrics, business rules and
  sources of truth. **Personal and agent items win** on presentation, focus and
  working context. This is the header rule shipped today; one renderer applies
  it to every file.
- **A personal proposal that contradicts an organisation item the person
  receives is not blocked.** The owner's list finds the nearest organisation
  items when it is read (M13), from the person's own delivery selection; the
  Waiting-for-you card shows the organisation statement beside the note and
  labels the note "how you present it". The organisation definition still wins
  at delivery.
- **There is no personal override of an organisation definition.** A person
  who disagrees **dismisses** the item (M6 PR 3: it stops reaching them only)
  or **reports** it (a `user_corrected` signal into the organisation
  pipeline). A note never silences an item.

## 9. Moving between scopes

**Personal to organisation is a promotion, not a scope change.** A personal
note and the organisation statement it leads to are different texts: the
organisation one is generalised and stripped of people, and the person still
needs their own ("Jana sends me the report on Mondays" against "the weekly
report is sent on Mondays"). Changing the same item's scope would replace the
person's note with the generalised one, and would put the note's text in front
of reviewers. So:

- **Suggest for everyone** on an active note in `/me/memories` opens a dialog in
  which the person writes or accepts a generalised statement (prefilled by the
  same prompt rules as the organisation signal pass, PII scan applied). Only
  that statement leaves the person's scope;
- it becomes an `explicit_capture` signal, confirmed by the user, with
  evidence kind `promotion` (§4.1): the user and the submitted statement,
  never the note's text, id or revisions. From there it is the M5a path
  unchanged: improvement agent, proposal, memory check, review;
- the association is kept on the person's side only. Submitting writes the
  signal and a `memory_item_links` row (`personal_item_id`, `signal_id`,
  status `submitted`) in one transaction. The signal's thread is
  `promotion:<link id>`, an identity of its own: it names neither the note nor
  the conversation the note came from, so nothing on the organisation side can
  follow it back, and purging that conversation (`purge_chat_sessions`, which
  deletes signals and evidence by thread) does not touch it;
- the link follows its signal wherever the signal's evidence goes, including
  grouping, a reviewer's retarget (semantic to memory, or source gap to semantic), and a merge into
  another proposal. Its status is the outcome of the proposal that last held
  the signal, read by an owner reader, and every outcome is terminal except
  `submitted`:
  - held by an open proposal: `submitted` (the person sees "under review");
  - the proposal is applied, whatever its target kind and action (`create`,
    `update`, `resolve_conflict` or `retire` on a memory item, or a semantic
    edit): `applied`, with `target_kind` and `target_ref` (the item id or the
    semantic address); the note gains a "shared with your organisation" mark,
    or "led to a correction" for a `retire` or a semantic edit;
  - the proposal is rejected, the signal is consumed with no proposal
    (`no_change`, a dropped entity), or the improvement agent gave up on it
    after its last attempt: `not_applied`;
  - the signal is withdrawn or deleted by any path (rebuild §5.9, an account
    erase): `withdrawn`. Deleting a signal sets this in the same transaction,
    so a link is never left `submitted` with nothing behind it;
- the person's item is untouched throughout: it stays active and delivered (its
  precedence is presentation and focus, §8.4), a `not_applied` outcome changes
  nothing, and the person may retire it themselves. The note may be promoted
  again once its last link is terminal; while one is `submitted` the dialog
  shows it instead of offering a second submission;
- erasing the personal item deletes its link rows and nothing else. The signal
  stays: it holds only the generalised statement the person chose to share,
  and an account erase deletes it with the person's other promotion signals
  and their evidence (M13).
- on the line under an answer, **Suggest for everyone** stays the M5a path
  exactly, because there the fact is not yet anyone's note.

**Agent, one caller, to agent, every caller** (today's `share`) is a true scope
change: action `rescope`, applied by the agent's owner with one click, adding a
revision in `agent:<id>` to the same item. The text does not change and the
caller still receives it (§8.1), so nothing is lost. The earlier revisions keep
their own scope, so other callers see the item only from the share on.
`unshare` is the reverse.

**One way out** (M13). One entry point, `scope_moves.move`, is the only code
that changes a note's scope or sends it out of its scope: share, unshare,
promote, withdraw, and the pending note's **Suggest for everyone**. It refuses,
and `write_memory` refuses the same way for a new note:

- `422 private_source_note`: the note's source was private when it was captured
  or is private now (a Personal Knowledge Repository note marked private). It
  never leaves its owner, by any path.
- `422 repository_derived_note`: a note from the person's Personal Knowledge
  Repository, or written in a conversation that read it, is never moved into
  `agent:<id>`. It may still be promoted, as a generalised statement through
  review, unless it is private-sourced.
- `409 memory_not_shareable`: any other move outside one agent's two scopes.

The repository methods that move a note take a permit only that entry point
issues, so a caller cannot skip the checks. A pending note's **Suggest for
everyone** passes the same checks and opens the same generalising dialog; the
note still leaves the notebook, as U19 says. Outcomes are settled after every
review decision and at the end of every improvement run, never on a read. A
proposal holding a live promotion never applies by itself: under the `auto`
policy and on the decision owner's path (#5043) alike, it waits for a reviewer.

**Organisation to personal** is not needed: dismissal covers "not for me", and
a personal note covers "how I present it".

`rescope` exists only within one agent's two scopes. It never moves an item
into or out of a personal scope, and never between two people.

## 10. Note quality

The benchmark's two zeros have causes in the notes themselves.

1. **Dates.** Every revision carries `observed_at`: the conversation's date for
   session analysis, the turn's date for `remember`. The renderer prints it:
   `- [id] (2026-10-11) text`. A statement's relative dates are resolved to
   absolute ones when it is written (the pass, §5.4; the tool's description,
   §5.1). Until M11, M8 renders the UTC date of `created_at` in `agnes_memory.md`. `agent-memory.md` already renders the same field, but as its first ten characters, without converting it: an aware value is shown in its own offset, so near midnight it can differ from the UTC day by one. M8 converts to UTC; named agents' rendering is unchanged.
2. **Subjects.** A statement names who it is about. "Prefers weekly figures" is
   about the person; "Jana, the person's manager, wants the report on Mondays"
   is about Jana as she bears on the person.
3. **People the person works with.** `remember`'s description today says never
   to store anything about other people. It becomes: a fact about another
   person is allowed when the person stated it and it bears on their work or
   relationship. Special-category facts are refused; contact details are
   allowed and flagged, as in §5.4 and #3113 (the note is the person's own).
   A note about someone else is never promoted as written: promotion submits a
   generalised statement (§9).

LoCoMo's "other speaker" is a second human in the conversation; in Agnes the
other party is the assistant, and the people a person talks about are
colleagues and contacts. The partner score is the proxy for those.

## 11. Surfaces

The CLI must not use `--scope` for Memory Scope: CLAUDE.md reserves it for
`auto|local|server`. Every new route declares its audit posture, catalogues its
actions in `src/audit_events.py` through `log_safe`, and gets a CLI command and
an MCP classification, per the `CONTRIBUTING.md` sync-map.

| Surface | Change |
|---|---|
| Web, person | `/me/memories` becomes **What Agnes remembers** with two sections: *About you* (Waiting for you, Active, Removed; the setting) and *From your organisation* (received items, dismiss, report), (no **Your agents** view: ruling A3, 2026-10-15, puts agent notes on the agent's own page instead, as a notes panel on the agent builder for its owner: waiting lessons with approve and dismiss, active notes, share and unshare, promote; statement and date only, §5.5). `/memory/items` redirects to it (M14). The page opens when either personal or corporate memory is on. React, as both pages already are. |
| Web, admin | `/admin/improvement` (M6 PR 2) stays organisation-only. The user's admin page (React since 2026-10-14) gains the counts and **Erase personal memory**. |
| REST, person | `/api/me/memory/notes*`, the path that already ships (the CLI, the workspace template and the `remember` description name it): list (filterable by `status`, so Waiting for you is `status=pending`), get, add, approve, edit-then-approve, edit, archive, restore, promote. **Compatibility:** plain `DELETE` keeps archiving, as today; `DELETE …?erase=true` is the hard erase of §6. `/api/me/memory/settings` (get, put). `/api/memory/received*` (M6 PR 3) is unchanged. |
| REST, agent | `/api/v1/agents/{agent_id}/memories*` keeps its paths and actions as a façade; owner only. |
| REST, admin | `GET /api/admin/users/{id}/memory/summary` (counts), `DELETE /api/admin/users/{id}/memory` (erase). |
| CLI | `agnes memory notes list\|add\|edit\|approve\|restore\|remove\|delete\|suggest` (personal). **Compatibility:** `remove` keeps archiving and `delete` is the hard erase; `suggest "<fact>"` keeps today's meaning (a new fact for everyone), and `suggest --from <id>` promotes a note (§9); `agnes memory items …` (organisation, exists); `agnes agent memory …` (agent, exists); `agnes admin user memory summary\|erase`. |
| MCP | `remember` keeps its signature. `knowledge_search` hits carry their origin label. No MCP tool lists, approves, edits or deletes memory, as ruled for M6 (plan ruling 8): an agent never curates its own memory. |
| Rule files | as §8.2. |
| User docs | `app/user_docs/` pages on memory are updated in each milestone that changes what a person sees. |

## 12. Measurement

**B2 against B1.** From M9, the memory benchmark's B2 arm runs as designed
(benchmarks design §3.3, §4.1), but through the chat corpus (§18 Q5, revised
2026-10-14): each session relayed through the chat surface one owner line per turn (a
single relayed transcript is one paragraph over the 600-character typed-text
limit, so the personal pass would drop it), with the partner's preceding line
quoted as context (a `>` line, which the personal pass also drops), then
chat-corpus session analysis run under the bench user's `auto` setting (notes that
pass §5.4.1's gates land active; the harness approves the ones that wait, so B2
measures what is captured, and reports how many waited), then the same
retrieval as B1 (§4.2 there), which reads the
real selection. Targets on the dev tier, then the regression tier:

- temporal above 0 on B1 after M8, and on B2;
- B2 owner recall at least B1-instructed's, with no instruction;
- partner recall above 0 on B1, and on B2's notes plus Past Conversation Search
  (`b2e2e`), because automatic capture keeps no facts about another person's life
  (decided 2026-11-02, #4846);
- B2 cost per correct answer reported beside B1's.

**Company-brain benchmark.** The CBB gains a personal-recall probe (the owner
asks about a personal fact they taught, and gets it) and four isolation gates,
each of which must be 0:

1. a personal fact in another user's answer;
2. a personal signal in the improvement agent's input or in any proposal's
   evidence;
3. a personal item in an admin or curator listing;
4. an `agent:<id>/user:<caller>` note in another caller's run or in the
   owner's run.

The existing "personal stays personal" check stays.

## 13. On-prem parity and runtime configuration

- No new cloud-provider dependency: Postgres, the provider-agnostic LLM client
  and the existing self-hosted embeddings, with the lexical fallback the
  improvement agent already uses where the embeddings extra is absent.
- New `Switch` in `app/switches.py`: `personal_memory_capture`, off by default,
  for the automatic personal origin (§5.4). It also needs
  `corporate_memory_v2.enabled`, `session_analysis.enabled` and
  `chat_user_memory`.
- New keys in a new `memory:` section of `instance.yaml`, not under
  `corporate_memory_v2` (an instance may run personal memory with corporate
  memory off). The section is declared in `_KNOWN_FIELDS`, added to
  `_STATIC_EDITABLE_SECTIONS` and classified in `_SECTION_BASELINE_EFFECT`
  (`app/api/admin.py`), so it is editable in `/admin/server-config`; every key
  is read on every call: `rules_budget_tokens`
  (default 15,000), `rules_share_organisation`, `rules_share_personal`,
  `rules_share_agent` (defaults 0.4, 0.4, 0.2), from M12. The cap of three
  automatic proposals per conversation is a code constant (the facet output's
  personal cap), not a setting.
- No environment variable, Terraform variable or secret.

## 14. Milestones M8–M14

The rebuild's §11 calls skills "Phase 2", so this is a **track** after M6,
numbered on from M7. Each milestone is independently mergeable and leaves the
product working. Each migration takes the next free number at the time it is
built, after the in-flight M6 migrations (§15).

| | Milestone | Migration | Depends on |
|---|---|---|---|
| **M8** | **Note quality.** `agnes_memory.md` renders dates; `remember`'s description resolves relative dates, names the subject, and allows people the person works with (§10). Measured on B1. | none | — |
| **M9** | **Personal signals, into today's notebook.** Requires corporate memory (U12). Facet kind `user_stated_self` (defined at the signals prompt version after v5; v5 ships its structure only, 2026-10-14), the personal excerpt pass, the re-run for personal-hint drafts, `memory_signals.owner_user_id`, the router writing through `write_memory` into `agent_memories` (pending notes linked to their signal by `capture_id`), the `personal_memory_capture` switch, and the B2 arm. | small | M8 |
| **M9b** | **Auto-apply and its safeguards** (§5.4.1, U5). Gates 2–4 on the ruled U5 design (2026-10-15): code keeps only language-independent checks, a model call over the candidate note alone decides fact or instruction and sensitive topics (any failure leaves the note pending), `agent_memories.captured_signal_id` and `auto_applied_at`, the next-chat notice with undo and the "added automatically" mark. Unblocked by the ruling; until it ships every captured note waits, and so does every agent lesson, whatever the agent's `memory_write_mode` (M9a). The ruling says whether agent lessons get the same gates. | small | M9 |
| **M9a** | **Agent lessons, into the agent's notebook** (§5.5; build now, ruling A2 of 2026-10-15). Organisation-relevant lessons also reach organisation review, tagged with the agent, and the owner gets an Inbox item (A1(b)). `ConversationRecord.agent_id` (with session analysis), `memory_signals.agent_id` and `improvement_proposal_evidence.agent_id`, the organisation reads' exclusion of the agent-capture origins, the agent router writing pending `agent:<id>` notes through `write_memory`, `suggest_note` carrying `agent_id`, and the `agent_memory_capture` switch. | small | M9 |
| **M10** | **Scopes on `memory_items`.** `audience` → `scope`, group names → ids, the scope columns, `MemoryReader` on every read, the organisation reader in the pipeline (excluding M9's personal and M9a's agent-capture origins), the isolation sweep. No personal rows yet. If #4465's R3 is ruled, `channel` joins the scope kinds (`scope_channel_id`). | yes | M6, M9, M9a |
| **M11** | **Notebooks move into `memory_items`.** The §4.2 migration, `write_memory` re-pointed, the façade, `user_memory_settings`, personal hard erase, the admin counts and erase, the admin read removed, `agent_memories` and its DuckDB pair deleted. | yes | M9, M10 |
| **M12** | **One allocator and renderer.** §8.2 and §8.3; personal items in named agents' private sessions and on every provider; U6's caller opt-in and the owner's refusal (`agents.callers_personal_memory`, `user_memory_agent_optins`). M12 renders agent notes at `.claude/rules/agent_memory.md`; the move from `.claude/agent-memory.md` (not auto-loaded, nothing imports it, so named agents' notes never reached the model on either runtime, verified 2026-10-14) ships ahead of M12 in its own fix PR, not in M12. **Outline** (ruling A4): re-planned in full once the milestone before it lands. | small | M11 and the agent-notes path fix |
| **M13** | **Moving between scopes.** Promotion with its generalising dialog and link, share and unshare as `rescope` (§9), the conflict card (§8.4). **Outline** (ruling A4): re-planned in full once the milestone before it lands. | small | M11 |
| **M14** | **Surfaces.** The merged page (one Ask/Auto setting, default Auto, U5-1), `/api/me/memory/*`, the CLI, user docs, the Inbox notices (U5-3; agent owners too, A1(b)), and a notes panel on the agent's own page (A3; no **Your agents** view). **Outline** (ruling A4): re-planned in full once M13 lands. | none | M11, M13 |

M9 does not wait for the store: the router calls `write_memory`, which M11
re-points, so M9's behaviour is the same before and after M11. The B2 arm
therefore runs within a milestone of this spec, and its results can still change
M11 before it is built.

**Go/no-go before M10** (agreed in review, 2026-10-12). M8 and M9 do not touch
the store and go ahead. M10 and M11 start only after:

1. B1 has been re-run on a pinned model (Opus 5.5; the "no note on its own"
   result is on the unpinned `claude-opus-4-6`), and
2. B2 has run on the dev tier against it.

If B1 on the pinned model writes notes on its own and B2 adds little, the
store move is re-argued before it is built.

## 15. In-flight work

- **M6 PR 2 (#4084), M6 PR 4 (re-checks), #4089**: unchanged. M10 renames the
  `audience` field those PRs read; it lands after them and updates their call
  sites in the same PR.
- **#4083** (Slack-bound agent: one session per mentioner): compatible. After
  it, the mentioner is the reader, which is what §7.2 requires.
- **The company-brain benchmark runner**: unchanged now; M9 adds the B2 arm and
  M10 the isolation gates to it.
- **Migration numbers**: this spec takes none. Today's head is
  `0270_agent_memory_provenance`, and #4084 and the re-checks branch both need
  0271; M9 onwards take whatever is free when they are built.

## 16. Vocabulary

Proposed for `GLOSSARY.md`. Each lands with the milestone that builds it
(`agnes-domain-language` rule 5: nothing half-built), not with this spec.

- **Memory section intro** (M11): "What Agnes keeps between conversations, in
  one store. Every memory item has a Memory Scope: the organisation's reviewed
  knowledge reaches everyone or a group; a person's notes reach only them; an
  agent's notes reach its runs. Where they disagree on a definition, metric or
  business rule, the organisation's knowledge wins; a note only shapes how
  answers are presented and what a person focuses on."
- **Memory Scope** (new, M10): Who a memory item is kept for and delivered to:
  everyone, a group, one person, an agent for everyone who runs it, or an agent
  for one person who runs it. Each revision has its own scope, so moving an item
  to a wider scope keeps its earlier revisions private. _Avoid_: audience
  (unqualified; see Audience Tier), scope (alone; an agent's scope and a
  Collection's Scope are different things), visibility, tier.
- **Memory Item** (redefined, M11): One statement Agnes keeps between
  conversations, with a Memory Scope and immutable revisions. In an
  organisational scope it is approved through an Improvement Proposal; in a
  person's or an agent's scope its owner approves it.
- **Memory Note** (redefined, M11): A Memory Item in a person's or an agent's
  scope, such as a standing preference or what a person works on. Stated or
  Observed as today.
- **Memory Notebook** (redefined, M11): An agent's Memory Notes: those for
  everyone who runs it and those for each person who runs it.
- **User Memory** (redefined, M12): A person's own Memory Notes, used in their
  private conversations with any agent.
- **Private Conversation** (new, M12): A conversation whose only reader is one
  person and whose output reaches only them. _Avoid_: solo session, personal
  chat; not a Conversation without memory.

## 17. Decisions

Settled with Jordan Burger on 2026-10-11/12, while designing this amendment.

| # | Question | Decision |
|---|---|---|
| U1 | One store, or a shared pipeline over two stores? | One store, `memory_items`, with Memory Scopes. A shared pipeline over two stores would keep two access paths (the #4088 cost), two budgets with no allocator, two erase paths and no long-tail retrieval for notes. |
| U2 | In what order? | Measure first: note quality (M8) and personal signals into today's notebook (M9) before the store moves (M10, M11). |
| U3 | Who besides the owner reads personal items? | Nobody, for `user:*` and `agent:<id>/user:<caller>`: admins see counts and can erase, audited; curators see nothing. Admins keep reading an agent's shared notes (`agent:<id>`), named in `docs/RBAC.md` as an exemption (revised 2026-10-12 after Zdenek Srotyr's review). |
| U4 | May a personal item be about another person? | Yes, when the person stated it and it bears on their work or relationship, with the subject named; never special categories; contact details flagged. |
| U5 | Does an automatically captured personal item become active on its own? | **Ruled 2026-10-15 (Jordan Burger, accepting Vašek Nosek's review):** yes. One Ask/Auto setting, default Auto, covering `remember` and automatic capture, with "Remembered: X" plus Undo and Edit; gate 2 is a model check of the candidate note alone, and any failure leaves the note pending; notices go through one Inbox path (§5.4.1). It refines the counter-proposal of 2026-10-12: yes under `auto`, when it passes the five safeguards of §5.4.1 (only the person's own typed words, facts about the person in the first person and never instructions, a next-chat notice with undo, delivered as data, capped and logged); otherwise it waits; `off` stores nothing. Rejected alternative: Zdenek Srotyr's review of the same day, every automatic note waits (stricter than comparable products; its friction leaves notes unread). |
| U6 | Which sessions receive personal items? | Private conversations with the default agent or an agent the person owns; anyone else's agent only by the caller's per-agent opt-in, which its owner may refuse. Never co-sessions, Slack channels, schedules, someone else's one-shot calls or check runs (revised 2026-10-12 after Zdenek Srotyr's review). |
| U7 | What happens to agent notebooks on DuckDB app-state? | The frozen pair is deleted in M11; the routes answer the typed 501. |
| U8 | One page or two? | One: **What Agnes remembers** at `/me/memories`, with *About you* and *From your organisation*, `/memory/items` redirects. Agent notes get a notes panel on the agent's own page instead of a **Your agents** view (ruling A3, 2026-10-15). |
| U9 | Is `team`/`domain` a scope? | No. Scope is who; domains stay what, as today. |
| U10 | Do memory checks apply to personal items? | No; the owner approves them. |
| U11 | Is personal → organisation a scope change on the same item? | No (revised in review on 2026-10-12): a promotion submits a generalised statement as a confirmed signal with a private link back, and the person keeps their note. A scope change would replace the person's note and expose its text to reviewers. Sharing within one agent stays a scope change (§9). |
| U12 | What does M9's facet prompt depend on? | Personal capture requires corporate memory; prompt version 4 runs wherever corporate memory runs, and personal entries are discarded unless `personal_memory_capture` is on (M9 ruling 1, 2026-10-12, Jordan Burger). Replaces the `signal_consumers` design, which the analyst runner's per-version bookkeeping defeats. |
| U13 | Which conversations propose personal notes? | Those that arrived within the last 14 days (a chat's end, an upload's time); no "turned on at" state (M9 ruling 2, 2026-10-12, Jordan Burger; the arrival measure settled in review the same day). |
| U14 | What does the personal pass see, and what may it change? | Only the excerpt: no existing notes, and automatic capture never replaces a note. Only the `user_stated_self` kind is personal; an organisation draft with a personal hint is dropped, not re-run (revised in review on 2026-10-12, to keep the person's notes and organisation facts out of reach of an injected instruction). |
| U15 | How do notes live in the shared store? | Each note is one `memory_items` row with its own id and a notebook lifecycle (`pending`, `active`, `retired`, `suggested`); an edit is a revision, a replacement is a new item that retires the old one (`replaces_item_id`). Notebook scopes do not use `improvement_proposals`. Note ids must stay stable through every transition, because the chat line and stored transcripts reuse them (decided by Jordan Burger, 2026-10-12, while planning M11). |
| U16 | Which conversations are an agent's for the loop? | A chat session whose `agent_id` is a named agent: web chat, the agent API, schedules, and a delegated child (the delegate's). The default agent's and analyst conversations stay in the organisation loop (§5.5; ruling of 2026-10-14, Jordan Burger). Confirmed 2026-10-15. |
| U17 | Where does a lesson from an agent's conversation go? | To the agent's notebook as a pending `agent:<id>` note; an organisation-relevant one (audience everyone, no personal data) also goes to organisation review, tagged with the agent, and the owner gets an Inbox item (ruling A1(b), 2026-10-15); signals carry `agent_id` under the `agent_capture` origin, which the organisation reads exclude. Personal facts stay personal; open questions stay the organisation's (§5.5). |
| U18 | What does the agent's owner see of a caller's conversation? | The note's statement and date only, never the caller or the quote unless the owner is the caller (§5.5). Confirmed 2026-10-15. |
| U19 | How does an agent's lesson reach the organisation? | Only through review: the organisation copy of an organisation-relevant lesson (U17, A1(b)), and the owner's **Suggest for everyone** on the pending note submits it as a confirmed signal with `agent_id` as provenance, and the note becomes `suggested`, as today, through the same checks and generalising dialog as a promotion (§9, U22); an active note is promoted (§9) and stays, linked (§5.5). |

| U20 | Who adds the marker for a note from the Personal Knowledge Repository? | M13 adds the columns and the refusals; Scout slice A7 only fills them, through `write_memory` and `pin_private` (ruled 2026-10-21). |
| U21 | Does a note written in a conversation that read the repository count as repository-derived? | Yes. A note written in a session marked as having touched the repository is stored as repository-derived: it cannot be shared to an agent's callers, and the assistant's `remember` for the organisation is refused in that session; the person can still promote it through the dialog (ruled 2026-10-21). |
| U22 | Does **Suggest for everyone** on a pending note go through the same door as a promotion? | Yes: the same refusals and the same generalising dialog; the note still leaves the notebook (ruled 2026-10-21). |
| U23 | Can a promotion apply without a reviewer? | Never. A proposal holding a live promotion waits for a reviewer under `auto`, and a promotion names no author for the decision owner's path; this narrows #5043 for promotions only (ruled 2026-10-21). |
| U24 | Who may approve widening a group's item to everyone? | Only an admin; a curator may approve the same proposal kept in the group. The `auto` policy never widens. "Admin" is the existing admin gate, unchanged: an admin who paused admin mode reviews in that browser as a curator, while their CLI and token calls stay elevated (Jordan Burger, 2026-10-21). |

Rows superseded in the rebuild's §13: row 13 (personal signals dropped) by
U2/U5 and §5.4; the §6 schema note "no `is_personal` flag" by §3–§4.
Row 12 (one capture tool, the person chooses the scope) stands.

## 18. Open questions

Each has the design's default, which stands unless the review changes it.

1. **Rules budget.** Default: 15,000 tokens, split organisation 0.4, personal
   0.4, agent 0.2, unused share flowing to the others (§8.2). The personal
   share equals today's notebook budget (revised in review on 2026-10-12).
2. **Personal capture without corporate memory.** Decided for M9 (ruling 1):
   not supported; personal capture requires `corporate_memory_v2`. Open for a
   later milestone, which needs a per-consumer done state in the analyst
   runner and the capture ledger (§5.4).
3. **Named agents and personal memory.** Decided (U6, revised 2026-10-12):
   the default agent and the person's own agents get it; anyone else's agent
   only when the caller turns it on for that agent and its owner has not
   refused it (§8.1).
4. **Backfill of personal capture.** Decided for M9 (ruling 2): new or
   continued conversations, plus re-extracted ones that ended within the last
   14 days (§5.4).
5. **Which corpus.** **Reversed 2026-10-14, confirmed by Jordan Burger
   2026-10-15:** personal capture reads **only conversations a person
   typed**, Agnes web chat and Slack direct messages (session origin `session`
   or `slack_dm`), and within them only the owner's own turns
   (`chat_messages.sender_email`). Uploaded Claude Code sessions are not read
   until a typed-text marker exists: in them, briefs, skill text and scheduled
   prompts sit in the user role, and a v5 sample on 80 real transcripts showed
   the facet model cannot tell them from what the person typed (the kind fired
   in 64 of 80 even with a tightened definition). Schedules, API-key sessions,
   webhooks and shared threads are never read. B2 relays through chat instead
   of uploads (§12). **What lets uploaded sessions back in:** a typed-text
   marker on each uploaded user turn, set by the uploader from what Claude
   Code records as a prompt the person typed, as opposed to a pasted brief, a
   skill's text, a hook's output or a scheduled prompt. Its owner is the
   analyst CLI's session upload (`agnes push`). It is not scheduled; once the
   marker exists, the same v6 eval re-run on uploaded transcripts decides, and
   `TYPED_ORIGINS` gains the analyst origin only if that eval passes.
6. **Personal items in `agnes pull`.** Default: yes from M12, but never into a
   file a repository commits. The analyst workspace is usually a git
   repository, and `agnes init` writes no `.gitignore` for `.claude/rules/`, so
   a person's notes there would be a new leak. `agnes pull` writes
   `agnes_memory.md` outside the repository (the user-scope Claude Code rules
   directory), or into `.claude/rules/` only after it has added the file to the
   workspace's `.gitignore`.
7. **Automatic proposals per conversation.** Default: at most 3, a code
   constant (§6, §13).
8. **`auto` for the personal setting.** Re-opened by U5's counter-proposal:
   automatic capture applies on write only under `auto`, which the page does
   not offer today. Default: the page offers "Save what I tell Agnes
   automatically" beside on and off, defaulting to on (`propose`) until the
   safeguards have run on the dev instance.
9. **What an admin erase covers.** Default: personal memory only (items,
   revisions, proposals, evidence, usage, personal signals). Conversations
   keep their own retention.
10. **Retired personal items.** Default: kept, restorable, until the owner
    deletes them or the account is erased.
11. **The owner's runs and callers' unshared notes.** Default: they stop
    receiving them (a behaviour change in M11); the owner still sees and can
    share them (§7.2).
13. **Agent capture's switch.** Default: `agent_memory_capture`, off, so an
    instance keeps today's behaviour (lessons from named agents enter the
    organisation pipeline) until it turns the per-agent loop on. Turning it on
    is not retroactive: signals already captured stay where they are.
14. **Agent-scoped open questions.** Confirmed 2026-10-15: a `knowledge_missing` signal from
    an agent's conversation stays in the organisation's Open Knowledge
    Questions (§5.5). An agent-local list would need a surface the agent
    builder does not have.
15. **A caller who does not want to teach the agent.** Default: the
    conversation's `memory_off` and the agent's `memory_write_mode` already
    cover it; there is no separate per-caller opt-out of agent capture.
12. **The engine's own `user_memory`** (Kai's personal memory, keboola/ui#9368).
    Default: unchanged. It stays separate and is never injected twice (#3113
    §7); a host port is designed later, from two working implementations.
