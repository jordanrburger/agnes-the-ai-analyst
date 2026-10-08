### Added
- **Conversations and agent runs carry a web link.** Every row of
  `GET /api/chat/sessions` and every agent run (`GET /api/v1/agents/{slug}/runs`,
  the run detail and `/api/v1/agent-runs/attention`) now has a relative `url`,
  `/chat?session=<id>` (`null` for a run without a conversation, or one the
  caller cannot open), so REST, MCP
  and `--json` callers can open the conversation without building the link.
  `agnes chat sessions` and `agnes agent runs` print the absolute link in their
  human output. No existing `--json` shape changed: `agnes chat sessions --json`
  is still a bare array without flags, and `agnes agent runs --json` keeps
  `{data, has_more, next_cursor}`.
