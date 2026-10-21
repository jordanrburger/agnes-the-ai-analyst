### Changed
- **Corporate memory's Impact now covers analyst conversations and every
  Conversation Theme, Category and Topic.** `GET /api/memory/impact`, the
  Impact page and `agnes admin memory impact` compare conversations that used
  a memory item with those in the same Conversation Topics that used none,
  per Topic by its durable taxonomy node (so the numbers hold across refits)
  and rolled up to Category and Theme. Analyst conversations count alongside
  chat; an analyst corpus with no recorded usage in the window is shown as
  not attributable yet and left out of the comparison. The response replaces
  `corpus` with `corpora` and the per-run `topics` (integer `topic_id`) with
  `topics`, `categories` and `themes` keyed by `node_id`. The taxonomy tree
  and node reads (`GET /api/admin/session-analysis/taxonomy`, `taxonomy
  show`, MCP `admin_session_taxonomy`) carry each node's `impact` next to its
  `health` while corporate memory is on. See `docs/session-analysis.md` →
  *Impact per node*.
