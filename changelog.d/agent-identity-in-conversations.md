### Added

- Every conversation now says which agent answered it, in the chat header and in
  the conversation list on every page. A named agent wears its own initials in
  the agent accent; the plain chat wears a neutral glyph and the instance's own
  name. Previously only agents you had built yourself were named, and only
  inside `/chat` — the rail's list could not name one at all.
- Conversations nobody started — a scheduled run, or one agent delegating to
  another — are labelled `Automated` wherever they are listed.

### Changed

- The rail's recent-conversations feed no longer includes automated runs. It is
  five rows whose job is resuming your own work, and one agent on a daily
  schedule produces thirty conversations a month. They remain on `/chats`, which
  has search and an agent filter, and a pinned one still shows in the rail.
- `/chats` labels the API surface `Automated` rather than `API` — every session
  on it is one the caller did not start, which is the fact worth stating.

### Fixed

- A conversation whose agent had been deleted claimed to have run on the default
  agent. Agents are soft-deleted, so the name was still there to show: such a
  conversation now reads `<name> · removed`.
- `GET /api/chat/sessions` `agent_label` — the desktop client's label on the same
  row — keeps a removed agent's name too, instead of relabelling its
  conversations as the default agent's; the row's `agent_deleted` says it is gone.

### Internal

- `app/chat/agent_display.py` is the one resolution of "who answered" — name,
  default-ness, deleted-ness and monogram — shared by `GET /api/chat/sessions`
  and the `/chats` page, which had drifted. The monogram rule (one-word names,
  emoji, non-Latin and ideographic scripts) is derived server-side so the Jinja
  surface and the two JavaScript renderers cannot disagree about it.
- `GET /api/chat/sessions` gains `agent_name`, `agent_initials`,
  `agent_is_default` and `agent_deleted` beside the existing `agent_id`.
