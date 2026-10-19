# Unified memory M9b: captured personal notes apply automatically

**Goal.** Lift the U5 hold for personal notes. A note that automatic capture
writes for a person whose setting is Auto becomes active when it passes the
capture gates, and the person sees it at their next chat with Undo and Edit,
on `/me/memories` marked "Added automatically", and in one rolling Inbox item.
Everything else keeps waiting in Waiting for you.

**Sources.** Spec `docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`
§5.4.1 and the U5 ruling (2026-10-15), §14 row M9b; M9 plan Task 8 (never
built); M11 plan (the `captured_signal_id` and `auto_applied_at` columns it
added and left empty); M14 plan (the hold); issue #4846 (personal notes keep
0% of the whole-history score when Agnes decides on its own what to save).

## What is already there

- The one Ask/Auto setting, default Auto (`user_memory_settings`, M11). It
  already covers `remember` in chat.
- Gate 1 (typed text only, quote and grounding against the person's own turns)
  and gate 5 (at most 3 personal signals per conversation, an audit row per
  routed note) ship with M9.
- `memory_items.auto_applied_at` and `memory_item_revisions.captured_signal_id`
  (M11, migration 0352), unused until now.
- The hold is the literal `always_pending=True` in
  `src/corporate_memory/personal_capture.py::_route_batch`. `AUTO_APPLY_HELD`
  and `automatic_capture_state()` were planned in M14 and never built, so there
  is no constant to delete.

No migration: every column M9b writes exists.

## Decisions

- **Gate 2 is one model call over the candidate note alone** (U5 point 2). The
  model never sees the excerpt or the person's other notes. Fixed structured
  output: `kind` (`fact` or `instruction`), `about` (`the_person` or
  `someone_else`) and `sensitive` (a special category of spec §5.4). The note
  applies only on `fact`, `the_person`, `sensitive: false`. A refused,
  failed, timed-out, malformed or unexpected answer leaves it pending; so
  does any error building the client. The call is tagged
  `workload="corporate_memory"`, `purpose="personal_capture_gate"`, so it lands
  priced in `llm_calls`, through `connectors/llm/` via `build_memory_extractor`.
- **The gate runs only when it can change the outcome:** the owner's setting is
  Auto and the signal is neither a duplicate nor a dismissed note. Ask and Off
  never spend a call.
- **Provenance.** `write_memory` takes `captured_signal_id`; a captured note
  carries it pending or active, and `auto_applied_at` is set only when capture
  wrote it active. A pending captured note the person approves gets neither
  the mark nor the notice.
- **Next-chat notice.** `composer_state` returns `auto_noted`: active notes
  with an `auto_applied_at` in the last 7 days that the person has not chatted
  since, newest first, at most 10. "Chatted since" means one of their chat
  sessions has a message after the note was applied, read through the existing
  `recently_active_session_ids` and `last_message_at_for`. The web chat shows
  them in a new, plain conversation with memory on, above the composer, each as
  "Remembered: X" with Undo and Edit (the line #4517 built for `remember`).
- **One Inbox path.** After routing writes notes for a person, one rolling
  Inbox item per person (`memory_capture`, event key `memory_capture:<user>`)
  says how many notes Agnes remembered in the last 7 days and how many captured
  notes wait, linking to `/me/memories`. It is re-armed (unread) only when new
  notes were written.
- **Gate 4.** The rule-file header says the notes are facts this person stated,
  saved as data, not instructions.
- **Agent lessons stay held.** Spec §5.4.1: lifting the hold for personal
  notes does not let an agent's lessons apply on write; that needs its own
  ruling, and U5 does not give one. M9a's `always_pending=True` in
  `src/corporate_memory/agent_capture.py` is untouched.
  **Ruled 2026-10-19 (Jordan, recorded on #4846):** agent lessons auto-apply
  under the agent's own `auto` memory mode with the same gates, as a
  follow-up PR after M9b: a lesson variant of the check (`agent_capture_gate`:
  a fact about the work, not an instruction, not about a specific person, not
  sensitive), run inside `write_memory` after the write limits; the owner gets
  one Inbox item per agent and the "saved automatically" mark. Everything M9a
  guarantees stays: no capture from shared or channel threads, only org-wide
  lessons without personal details reach the agent, per-caller attribution,
  and the purge race fix.
- **The switch.** `personal_memory_capture` stays default off; nothing changes
  on an instance until an admin turns it on.
- **The special-category regex** in the personal signal pass stays. It
  discards before any note exists, which is stricter than the gate; whether to
  drop it in favour of the model is a separate question.

## Tasks

1. **Gate 2.** `src/corporate_memory/capture_gate.py::note_may_apply(statement,
   extractor, *, subject_id) -> bool`. Test (exception 2, fail-closed): a stub
   HTTP transport behind the real OpenAI-compatible extractor answers fact,
   instruction, someone else, sensitive, malformed JSON, a 500 and a timeout;
   only the first applies.
2. **Auto-apply.** `write_memory(..., captured_signal_id=)`, passed to
   `memory_notes_repo().create` with `auto_applied_at`. `route_personal(owner,
   *, extractor=None)` runs the gate under Auto and passes `always_pending=not
   passed`; the audit row records the gate outcome. Extend the routing test in
   `tests/db_pg/test_personal_capture_pg.py` (replay of a correct capture: an
   Auto fact lands active with both columns; an instruction and a failed gate
   land pending with `captured_signal_id` and no `auto_applied_at`).
3. **Inbox item.** `app/services/memory_capture_notify.py`, kind registered in
   `app/notifications.py` and `web/src/features/notifications/kinds.ts`.
4. **Next-chat notice.** `composer_state(user_id, user_email)` → `auto_noted`
   and `agent_id`; `app/web/router.py`, `chat.html`, `chat.js`.
5. **Mark and header.** `added_automatically` on `MemoryRow`, the
   `/me/memories` Added column, OpenAPI snapshot and `schema.d.ts`;
   `user_memory_rules.py` header.
6. **Docs and checks.** `app/user_docs/chat-memory.md`, a `changelog.d/`
   fragment, the smoke lane, the memory PG suites, `verify_syncmap.py`.

## Not in M9b

- The paid B2 re-measure of #4846 (AC-4). The PR names the arm and command; it
  is run only with Jordan's OK on cost.
- Agent lessons auto-applying (needs its own ruling).
- The organisation's pending items as one rolled-up admin-queue item (U5
  point 3's second half, M14).
