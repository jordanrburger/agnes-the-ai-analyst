### Added
- `GET /api/me` `features` (and so `agnes whoami --json` and the `whoami` MCP
  tool) now reports which destinations the web navigation offers the caller:
  `can_agent_conversations`, `can_agent_topics`, `can_chat_channels`,
  `can_notifications`, `can_personal_agent`, `can_artifacts`, `can_wallet` and
  `can_user_memory`. They come from the same checks the web navigation uses, so
  the two cannot disagree.
- `agnes chat conversations [--json]` lists your conversation with each agent
  and its open topics, marking what is unread; `--json` adds `main_unread` for
  the main conversation alone.
- `agnes chat conversation read <agent> --seq N` and
  `agnes chat topic read <topic-id> --seq N` mark a conversation or one topic
  read up to the agent post you displayed. `--seq` is required; marking the
  main conversation read never marks a topic.
- `GET /api/v1/sessions/{id}` and the paged `GET /api/chat/sessions/{id}/messages`
  return `agent_post_seq`, the agent-post counter read before the messages,
  on the response that includes the newest message (never on an older page), and
  `agnes chat transcript --json` and the `agnes chat --jsonl` `SESSION` record and
  `history` result carry it, so a client marks read exactly what it showed.
- `agnes chat --jsonl` `history` takes `before` and `limit` to read a long
  conversation one page at a time, newest first, answering `has_more` and the
  next `before`; a `SESSION` that opened a main conversation carries the
  `before` for the page older than its messages.
- `agnes notifications count [--json]` prints the Inbox counters (work that
  needs you, how much of it is new, unread updates, unread total), and
  `agnes notifications seen` resets only the "new" count without marking
  anything read or handled.
