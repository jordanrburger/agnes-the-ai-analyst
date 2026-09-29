### Added
- **The agent builder's conversation takes files.** On `/agents`, attach a
  Markdown outline (or plain text, CSV, JSON, YAML, SQL, log) with the
  paperclip, by dropping it on the conversation, or by pasting it, and the
  builder drafts the agent's configuration from it — the same file types,
  512 KB limit and 20,000-character reading cap as the Library builder. Text
  pasted or typed past the 4,000-character message limit is attached as notes
  the same way instead of being refused. The
  file's text is kept with the owner's builder conversation, never added to
  the agent itself; nothing is saved until Save. As on `/skills`, a
  file fills only empty fields: where the owner has already written something
  (instructions, role, name…), the builder offers the change with Replace /
  Keep current, and anything it wrote has an Undo. Works on both the
  chat-engine conversation and the one-shot fallback
  (`POST /api/agents/{id}/builder/turn` accepts `attachments`; a caller that
  lets the turn write gets the fields it would replace back as `offered`
  instead, and a file never switches a surface off).

### Changed
- **The builder's proposal card no longer calls existing text "yours".** On
  both `/skills` and `/agents`, the text a file would replace may itself have
  come from an earlier file, so the card now reads "What's there now stays
  until you choose", with Replace / **Keep current** (was Keep mine).
