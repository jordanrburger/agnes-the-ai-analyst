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
- **`GET /api/me`, `agnes whoami [--json]`, and the `whoami` MCP tool** —
  one call to learn who you are signed in as and what this instance offers
  you: account id, display name, email, admin/elevation state, credential
  kind, the rail's own feature flags, the instance's brand and externally
  reachable `web_url`, linked external identity, and onboarding journey
  progress (the same counters the web rail's onboarding card uses).
  `agnes whoami` is now a top-level alias of `agnes auth whoami` (same
  command, two names, like `self-upgrade`/`self-update`); its `--json`
  body carries `"source": "server"` on the normal path, or
  `"source": "cached_token"` when the server is unreachable and it falls
  back to the locally-stored token (clearly labelled "Offline" in the
  human output too — a reachable server's own refusal of the credential is
  never papered over this way, it is reported as the typed
  `not_signed_in` / `credential_expired` error instead). `agnes status
  --json` also gains `api_url`, `account_id` and `instance_id` so a client
  can key its cache before a `whoami` call succeeds.
- **`GET`/`POST`/`PUT /api/v1/agents*` rows gain an additive `card` field**
  (`app.agents_model.build_agent_card`) — the same status/role/counts/
  ownership/management projection the `/agents` web page's cards now render
  from, so the page, `GET /api/v1/agents`, and `agnes agent list --json`
  can never disagree about whether an agent is ready, whose it is, or why a
  PAT caller cannot edit or delete it from here.
- **`agnes auth status [--json]`** — a narrow, never-failing read of this
  machine's sign-in state (signed in, as which account/credential, until
  when), distinct from `whoami`'s fuller identity payload and non-zero exit
  on a rejected credential (spec §5.8). See `docs/HEADLESS_USAGE.md`.
- **`agnes auth logout` gains `--json`** and now best-effort revokes the
  stored token on the server before clearing it locally, reporting both
  outcomes (`{"signed_out": true, "server_token_revoked": <bool>}`); the
  local sign-out is unconditional even when the server-side revoke cannot
  be confirmed.
- **`cli/auth_errors.py`** — the one shared typed-error vocabulary for a
  rejected or missing credential (`not_signed_in` / `credential_expired`,
  spec §5.2), raised directly by `cli/v2_client.py` for every 401 and
  rendered identically by `agnes auth`, `agnes library` and `agnes chat`.
  The "no credential arrived at all" literal is now a single constant
  (`src/auth_error_literals.py`) shared between the server
  (`app/auth/dependencies.py`) and the CLI, so the two classifications
  cannot drift apart silently.

### Fixed
- **Hardening: an agent-scoped Personal Access Token (PAT) is now correctly
  classified as an agent credential everywhere, not silently read back as a
  full-authority session.** `generated_for.credential` (and every other
  `classify_credential` consumer) previously misread a durable agent PAT as
  a regular session — the widest authority any credential holds — because
  nothing stamped its kind onto the resolved user. No route accepted agent
  PATs before this change, so this was latent, not exploitable; it is fixed
  now so it stays correct as new routes are added.
