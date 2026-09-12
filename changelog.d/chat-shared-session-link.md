### Fixed
- **A shared chat-session link ("Shared with me" on `/chats`) 404'd for the
  invited collaborator instead of opening.** `openSession()` in the web chat
  client always mints its WS ticket via `POST /api/chat/sessions/{id}/ticket`
  and loads history via `GET /api/chat/sessions/{id}/messages` — the only
  session-open path it has, for the owner's own reload as much as a
  `?session=` deep link. Both routes checked strict row ownership, so a
  co-drive participant invited via `POST /api/chat/{id}/invite` got a 404 on
  every open, even though the co-drive backend (invite / join-ticket / leave
  / fork) already supported them end to end and `/chats` itself links to the
  exact same `chat_id` under "Shared with me". Both routes now also admit a
  live participant, matching the authority `chat_copresence` already reads
  for a shared session; the ticket route additionally points a participant's
  `ws_url` at the participant join route (`/sessions/{id}/join`) rather than
  the owner-only stream route, so the existing WS fan-out (`add_sink`) is
  used instead of the single-driver `attach` path. A stranger still 404s.
