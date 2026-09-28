### Internal
- Ask Agnes phase 2 (#2983): the `artifact-companion` chat profile —
  `chat_sessions.profile_context` (Alembic `0171`, Postgres-only) stores the
  server-owned binding `{artifact_id, version, agent_id}`; one validator
  (`app/chat/artifact_companion.py`) runs at creation, before persist, at the
  delivery boundary, before affirmative approval/question continuations and
  before every spawn, respawn, resume, reconnect and kai workspace fetch, and
  refuses (`chat.companion_denied`, error frame `companion_access`) rather
  than falling back to a plain chat. A pinned agent contributes instructions
  only (delimited block, fixed rules after it, no memories, no credentials,
  no exec profile, no unattended approvals, no delegation); the reader's
  default agent, grants and budget apply. Web surface only, hidden from the
  `/chat` rail, excluded from the analysis corpus, no co-session invite. No
  user-visible surface yet — the reader menu, page and settings ship
  separately.
- The `artifact-discuss` persona pages `artifact_read` with `next_offset` and
  names the untrusted-content fence.
