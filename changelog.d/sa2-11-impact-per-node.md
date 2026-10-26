### Changed
- **Corporate memory's Impact now covers analyst conversations and every
  Conversation Theme, Category and Topic.** `GET /api/memory/impact`, the
  Impact page and `agnes admin memory impact` compare conversations that used
  a memory item with those in the same Conversation Topics that used none,
  per Topic by its durable taxonomy node (so the numbers hold across refits)
  and rolled up to Category and Theme. Analyst conversations count alongside
  chat; an analyst corpus with no recorded usage in the window is shown as
  not attributable yet and left out of the comparison. The taxonomy tree
  and node reads (`GET /api/admin/session-analysis/taxonomy`, `taxonomy
  show`, MCP `admin_session_taxonomy`) carry each node's `impact` next to its
  `health` while corporate memory is on. See `docs/session-analysis.md` →
  *Impact per node*.
- **BREAKING** `GET /api/memory/impact` and `agnes admin memory impact --json`
  change shape. `corpus` (always `"chat"`) is replaced by `corpora`, a list of
  `{corpus, attributable, conversations, conversations_attributed,
  attributed_success_rate}` for `chat` and `analyst`. `topics` no longer lists
  the active run's clusters by integer `topic_id`; it lists Conversation Topics
  by durable taxonomy `node_id` (with `name`, `parent_id` and both success
  rates), and the new `categories` and `themes` lists carry the same rows
  rolled up. The plain-text output of `agnes admin memory impact` adds a line
  per corpus and per Theme, Category and Topic.
