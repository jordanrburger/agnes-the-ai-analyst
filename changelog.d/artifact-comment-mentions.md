### Added
- **Mention a person in an artifact comment, and link straight to any comment or reply.**
  On the review page, typing `@` in a comment or reply offers the people who can
  read that thread (for a new thread, the people who will be able to read it), and
  the person you pick gets an email and a live hint with a link to your comment.
  Someone who cannot read the thread cannot be mentioned: the write is refused
  with `422 mention_not_allowed` naming them. Every thread and every reply has
  **Copy link**; a reply's link (`#rv-reply-<id>`) scrolls to and highlights it.
  REST, MCP and the CLI accept `mentions` (emails or user ids) on a comment and
  a reply (`agnes artifact comment --mention <email>`), and comment and reply
  payloads now return `mentions`, and a created reply its own `url`. Delivery is a durable
  worker job (`artifact-mention-deliver`) that re-checks access when it runs and
  never sends the same mention twice. Always on; nothing to enable. Migration
  `0180_artifact_comment_mentions` (Postgres-only).
