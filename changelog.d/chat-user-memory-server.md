### Added
- **Web chat on the `kai-agent` provider can remember its user — server
  side.** With the new switch `features.chat_user_memory` on (off by
  default; needs a Postgres-backed instance and agent profiles), the agent
  can propose a note with a new `remember` tool, and the user's approved
  notes are loaded into every later conversation as
  `.claude/rules/agnes_memory.md`. In the default `propose` mode nothing
  is saved without an approval (`PATCH /api/v1/agents/{id}/memories/{mid}`
  today; the in-chat control follows — leave the switch off until it
  ships). A note records whether the user stated it or the agent observed
  it, and can replace an older note, which approval then retires; the
  memories API returns `origin`, `reason` and `replaces_id`.
  `POST /api/chat/sessions` accepts `memory_off: true` to start one
  conversation without the notes, and a default agent in
  `memory_write_mode: off` has none proposed or loaded. Off: nothing
  changes, and saved notes are kept.
  The `remember` tool and `POST /api/v1/sessions/{id}/memories` take a
  `scope` (`personal`, the default; `organization` is reserved and answers
  `501 organization_scope_unavailable` for now). A note that reads as an
  order to the assistant rather than a fact about the user (a slash
  command, a change to its configuration) is flagged: `flags` on the
  tool result and on each row of the memories API. The flag never blocks
  the save.

### Internal
- `POST /api/v1/sessions/{id}/memories` and the `remember` tool share one
  write function; the route's status codes, error codes and audit rows are
  unchanged.
