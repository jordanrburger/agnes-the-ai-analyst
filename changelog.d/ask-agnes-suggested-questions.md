### Added
- **Ask Agnes: suggested questions.** An artifact's Editor can write up to five
  short questions a reader would ask (`chat_suggested_questions` on
  `PATCH /api/artifacts/{id}`, MCP `artifact_settings`, `agnes artifact settings
  --chat-question "…" / --no-chat-questions`, and a one-per-line field in the
  detail page's Ask Agnes panel). Readers get them as one-click chips above the
  composer on the Ask Agnes page and in a "Discuss in Agnes" conversation
  (`/chat?artifact=…`) while the conversation is empty; a click puts the
  question in the box for the reader to edit and send. With none defined nothing changes: no
  chips on the Ask page, and `/chat` keeps its fixed pre-filled starter. While the
  instance switch `artifacts.chat.enabled` is off readers are offered none (the stored
  list is kept), setting a non-empty list is `409 artifact_chat_disabled`, and clearing
  is allowed.
  Postgres-only (migration `0175`); see `docs/artifacts.md` → *Companion chat*.
