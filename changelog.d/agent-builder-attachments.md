### Added
- **The agent builder's conversation takes files.** On `/agents`, attach a
  Markdown outline (or plain text, CSV, JSON, YAML, SQL, log) with the
  paperclip, by dropping it on the conversation, or by pasting it, and the
  builder drafts the agent's configuration from it — the same file types,
  512 KB limit and 20,000-character reading cap as the Library builder. The
  file is read, never stored; nothing is saved until Save. As on `/skills`, a
  file fills only empty fields: where the owner has already written something
  (instructions, role, name…), the builder offers the change with Replace /
  Keep mine, and anything it wrote has an Undo. Works on both the
  chat-engine conversation and the one-shot fallback
  (`POST /api/agents/{id}/builder/turn` accepts `attachments`).
