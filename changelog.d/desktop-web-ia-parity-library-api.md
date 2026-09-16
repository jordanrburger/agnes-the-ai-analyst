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
- **`GET /api/knowledge/search` and `agnes search` results gain an additive
  `open` field** (spec §5.9) — each hit now says whether a client should
  open it natively or in the browser: `{"native": {"destination":
  "library", "key": "<kind>:<id>"}}` for a hit whose type is a Library kind
  (`app.library_model.LIBRARY_DISPATCH`; today only `plugin` hits qualify —
  the same `key` a Library row itself carries, so a client already able to
  open a Library row can open this hit too), or `{"path": "<web path>"}`
  otherwise — a document (`chunk`) hit's own Library file page
  (`/library/{slug}/f/{file_id}`, via the new shared
  `app.library_model.library_file_href` builder, resolved with one
  caller-scoped batched corpus-slug lookup per response — never per hit),
  and every table/metric/glossary/knowledge hit's browser destination,
  mirroring the rail combobox's own `hrefFor`. The `{query, results,
  retrieval}` response shape is otherwise unchanged; the `knowledge_search`
  MCP tool carries `open` for free since it returns the same rows. `agnes
  search`'s human renderer prints the route inline (`[native:
  plugin:mp/name]` or `[web: /catalog/t/id]`).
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
  stored token on the server, reporting both outcomes
  (`{"signed_out": true, "server_token_revoked": <bool>}`). Local-first: the
  token file is cleared before the network call runs, so an interrupted or
  offline revoke never leaves the machine still signed in locally.
- **`cli/auth_errors.py`** — the one shared typed-error vocabulary for a
  rejected or missing credential, now shared by *every* CLI command (not
  only `agnes auth`/`library`/`chat`): `not_signed_in`, `credential_expired`
  (a token that simply needs renewing), and `credential_rejected` (a
  structural refusal — wrong-surface agent PAT, deactivated account, and
  so on — where the server's own message is shown verbatim instead of a
  generic "expired" claim that re-signing in cannot fix). Raised directly by
  `cli/v2_client.py` for every 401; `AuthError` subclasses the CLI's
  existing `V2ClientError` so every pre-existing command keeps rendering a
  readable message with the same exit code, and `cli/main.py`'s top-level
  handler renders the typed message for any command that does not
  special-case it. The "no credential arrived at all" literal is a single
  constant (`src/auth_error_literals.py`) imported by every server 401 site
  that raises it (`app/auth/dependencies.py`, `app/api/initial_workspace.py`,
  `app/api/data_apps.py`, `app/api/data_apps_proxy.py`) and by the CLI, so
  the classification cannot drift apart silently.
- **`agnes library upload <path> [--as <name>] [--json]`** (spec §5.10) — the
  CLI leg of the web's Library "+ Add -> Upload a file" modal. No new
  endpoint: it composes the same two calls the modal itself posts to
  (`POST /api/collections` then `POST /api/collections/{id}/files`, already
  exercised by `agnes collections create`/`upload`) and reads the resulting
  row back through `GET /api/library/{kind}/{id}` (5.2), so `--json` prints
  the exact `{row, detail, access}` envelope `agnes library show` does.
  Distinct from the chat composer's "Attach a file" (#2488), which puts a
  file into one conversation's workspace rather than the caller's own
  Library. The collection's default name strips the file's last extension
  (`notes.md` -> `notes`), matching the web modal's own single-file default.
  Mirrors the web modal's success/failure split too: a `422` on the file
  upload (one or more files rejected — unsupported type, over the size
  cap, …) is treated as SUCCESS, same as the web, since the collection it
  created still exists and its rejected file's reason is visible in the
  row's own detail; any OTHER failure of that call (413, a network error,
  5xx) deletes the just-created collection best-effort and reports whether
  that cleanup succeeded alongside the typed error. A name/slug conflict
  (`409`) on the collection itself gets a typed `reason` and a next step
  (`--as <other name>`), never a raw server string.

### Fixed
- **Hardening: an agent-scoped Personal Access Token (PAT) is now correctly
  classified as an agent credential everywhere, not silently read back as a
  full-authority session.** `generated_for.credential` (and every other
  `classify_credential` consumer) previously misread a durable agent PAT as
  a regular session — the widest authority any credential holds — because
  nothing stamped its kind onto the resolved user. No route accepted agent
  PATs before this change, so this was latent, not exploitable; it is fixed
  now so it stays correct as new routes are added.

### Internal
- **`clients/shared/vocabulary.json`** — the shared chrome-string catalog
  (spec §4) declaring every user-facing string the desktop and web chrome
  must say identically, plus a documented `desktop_only` exception list.
  `tests/test_vocabulary_catalog.py` renders the real Jinja templates
  through the seeded FastAPI app (never grepping the catalog against
  itself) and asserts each catalog string's text at its `web.selector`,
  with `{var}` placeholders wildcarded and `{brand}` resolved to the
  instance's own configured name; a string that only exists inside a
  `<script>` block or a standalone `.js` file carries a documented
  `"js": true` marker and is checked as a literal-in-source match instead.
