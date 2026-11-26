### Removed
- The "Today" digest of agent runs is gone from the Agents page and the Inbox,
  together with `GET /api/v1/agent-runs/recent`, the endpoint that only fed it.
  The `agents_inbox_next` switch keeps resolving Inbox items in place, the
  one-click fixes on a failed run card and the run reading on Agents.
