### Added
- **`GET /api/library` and `agnes library list`** — the same unified Library
  the web `/library` page shows (Knowledge and Capabilities, with owner,
  sharing and access state per row) is now reachable over REST and the CLI,
  paged with an opaque cursor. `agnes stack`, `agnes marketplace`,
  `agnes my-stack` and `agnes catalog` are unchanged and remain the
  specialist commands; the new surface is a read-only façade over the same
  server model.
- **`GET /api/library/{kind}/{item_id}` and `agnes library show`** — one
  Library row's detail fields (a plugin's version and inner skills/agents,
  a data package's tables and sync state, a hosted app's state and URL,
  and so on per kind) plus its Access block, over the same façade.
- **`POST`/`DELETE /api/library/{kind}/{item_id}/membership` and `agnes
  library add|remove`** — add or remove a Library row from what your
  agents can use, dispatched to the same underlying service each
  specialist page already uses (data packages/memory domains via `agnes
  stack`, skills/agent templates/plugins via the marketplace and store).
  Returns the row's authoritative post-change state; an action a row does
  not offer answers a typed refusal naming why.
- **`GET /api/chat/suggestions`, `agnes chat suggestions`, and the
  `chat_suggestions` MCP tool** — the chat empty state's "Suggested for
  you" starter prompts, now served from
  `app.chat.suggestions.build_suggestions` (ported from the client-side
  selection `chat_dashboard.js` used to do) instead of only existing in the
  web page's JS, so the desktop client and MCP agents get the same
  caller-scoped starter chips as the web page. The web page now fetches
  this endpoint instead of computing the list itself; each item also
  carries the same short relevance line (`description`) the retired JS
  arrays did.

### Fixed
- **Hardening: an agent-scoped Personal Access Token (PAT) is now correctly
  classified as an agent credential everywhere, not silently read back as a
  full-authority session.** `generated_for.credential` (and every other
  `classify_credential` consumer) previously misread a durable agent PAT as
  a regular session — the widest authority any credential holds — because
  nothing stamped its kind onto the resolved user. No route accepted agent
  PATs before this change, so this was latent, not exploitable; it is fixed
  now so it stays correct as new routes are added.
