### Internal
- Typed the `/api/stack`, `/api/stack/browse`, `/api/stack/subscribe`,
  `/api/memory/domains/{slug}`, `/api/memory/stats`, `/api/memory/{item_id}/vote`,
  `/api/memory/{item_id}/dismiss` and `/api/memory-domain-suggestions` responses
  with `response_model` (issue #3132) — no wire-shape change, pinned by
  `tests/test_api_response_typing_corporate_memory.py`.
- Added `GET /api/memory/overview`, a composite read of the Browse/Yours
  memory-domain lists and the admin pending-review count the
  `/corporate-memory` page computes, for the page's upcoming SPA rewrite
  (issue #3132).
