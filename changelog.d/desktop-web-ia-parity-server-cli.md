### Added
- **`agnes library` — one view of everything your agents can draw on.** `list`,
  `show`, `add`, `remove` and `upload` over the new `GET /api/library`, which
  serves the same rows the web Library page renders for the same caller, with
  a structured access model (`member`, `requirement`, `actions` with reasons)
  and server-provided labels. `POST`/`DELETE /api/library/{kind}/{item_id}/
  membership` dispatch to the same underlying service each specialist page
  already uses (data packages/memory domains via `/api/stack/subscribe`,
  skills/agent templates/plugins via the store or curated marketplace
  install), returning the row's freshly re-read, authoritative state — never
  an optimistic guess. The specialist commands (`agnes stack`, `agnes
  marketplace`, `agnes my-stack`, `agnes catalog`) are unchanged and
  cross-link the new façade. `library_list`/`library_show`/`library_add`/
  `library_remove` are its MCP foundation-tool siblings. `agnes library
  upload <path>` composes the same two calls the web's "+ Add -> Upload a
  file" modal posts to (`POST /api/collections` + `POST /api/collections/{id}
  /files`), distinct from the chat composer's per-conversation file attach.
  `agnes library list` takes its search term positionally (`agnes library
  list plugin`), with `--query` as the option form, and is server-only (no
  `--scope`: Library rows are never pulled locally).
  Reference: `docs/cli-library.md`.
- **Conversation management from the CLI.** `agnes chat sessions` now pages on
  the SERVER — `--limit`/`--cursor` are the route's own, replacing the interim
  local slice the listing shipped with — alongside `--archived`/`--all`
  filters (rows also carry `pinned`, `archived` and `agent_label`, pinned
  first then by last message); `pin`/`unpin`/`rename`/`archive`/
  `unarchive`/`delete [--permanent]` act on one, `files [download]` reaches
  the Files drawer, and `agnes chat transcript <id>` prints the whole thread
  (never capped) in the web's Copy transcript markdown layout. `agnes chat
  suggestions` and the `chat_suggestions` MCP tool serve chat starter
  prompts from the new `app.chat.suggestions.build_suggestions`, so a CLI or
  MCP caller no longer has to invent its own opening questions.
- **`GET /api/me`, `agnes whoami [--json]`, and the `whoami` MCP tool.** One
  call to learn who you are signed in as and what this instance offers you:
  account id, display name, email, admin/elevation state, credential kind
  (`session` | `user_pat` | `stack_pat` | `agent_pat`), the rail's own
  feature flags, the instance's brand and externally reachable `web_url`,
  linked external identity, and onboarding journey progress. `agnes whoami`
  is now a top-level alias of `agnes auth whoami` (same command, two names,
  like `self-upgrade`/`self-update`); `agnes status --json` gains `api_url`,
  `account_id` and `instance_id`.
- **`agnes auth status [--json]`** — a narrow, never-failing read of this
  machine's sign-in state (signed in, as which account/credential, until
  when), exit code 0 either way — distinct from `whoami`'s fuller identity
  payload and non-zero exit on a rejected credential. `agnes auth logout`
  gains `--json`, reporting `{"signed_out": true, "server_token_revoked":
  <bool>}` (local-first: the token file is cleared before the network call).
- **Shared typed credential errors.** `cli/auth_errors.py` gives every CLI
  command (not only `auth`/`library`/`chat`) one vocabulary for a rejected or
  missing credential: `not_signed_in`, `credential_expired` (needs renewing),
  and `credential_rejected` (a structural refusal, server message shown
  verbatim). Raised directly by `cli/v2_client.py` for every 401.
- **`GET /api/knowledge/search` and `agnes search` results gain an additive
  `open` field** — each hit now says whether a client should open it
  natively (`{"native": {"destination": "library", "key": "<kind>:<id>"}}`,
  for a hit whose type is a Library kind) or in the browser (`{"path": "<web
  path>"}`), mirroring the rail combobox's own routing.
- **`GET`/`POST`/`PUT /api/v1/agents*` rows gain an additive `card` field**
  (`app.agents_model.build_agent_card`) — the same status/role/counts/
  ownership/management projection the `/agents` web page's cards now render
  from, so the page, the API, and `agnes agent list --json` can never
  disagree about whether an agent is ready, whose it is, or why a PAT caller
  cannot edit or delete it from here.

### Changed
- **`agnes search` defaults to `--scope auto`** — the server answers (only it
  has the knowledge base, catalog, metrics and glossary), and when the server
  cannot be reached the workspace's own pulled documents answer instead,
  saying so. `--scope server` / `--scope local` pin it explicitly, `--local`
  still works, and every result set now names its origin (`source`) in
  `--json` too.
- **Chat starter prompts are available off the web page.** `GET /api/chat/
  suggestions` serves them to the CLI, the MCP tool and any other caller.
  The web `/chat` landing keeps its own agent-scoped starters, which are
  resolved server-side per selected agent and embedded in the page.
- **Agents cards come from one projection** (see above).
- **Search results say how to open them** — `open.native` for a Library row,
  `open.path` for a web page.
- **`GET /api/chat/sessions` and `GET /api/chat/sessions/{id}/messages`
  accept optional paging** (`limit`/`cursor`, plus `archived`/`all` on the
  sessions route) and return `{"sessions"|"messages": [...], "next_cursor":
  ...}` when any of those is passed — the historical bare-array response is
  unchanged for every existing caller that passes none of them.
  An out-of-range `limit` on either route now answers the typed
  `400 invalid_query` the Library uses (previously a bare `422`); the
  ceilings stay 200 sessions and 500 messages per page.

### Fixed
- **A paused conversation's sandbox is released before the conversation is
  deleted.** A paused sandbox is tracked only by the conversation's own row,
  so deleting the row left it allocated with nothing able to reclaim it; the
  delete now frees it first, or refuses when no process can.
- **A rating or comment can no longer outlive the conversation it was about**
  — a feedback write racing a permanent delete is now rejected by the
  database itself.
- **Archiving a conversation cannot leave its sandbox running unnoticed.**
  Archiving takes a conversation out of your history, so if its sandbox
  cannot be stopped (or, on a split deployment, the process that owns it
  does not confirm) the request is now refused and the conversation stays
  visible, instead of disappearing with a runner still attached.
- **On a split deployment, permanently deleting a conversation stops its
  sandbox.** Whenever another process is the one running the conversation —
  whether or not this one could run conversations at all — the delete asks
  that process to stop it and waits for it to confirm the sandbox is actually
  gone, refusing (retryably) when it reports a failure, does not answer, or
  when the coordination service is down and it cannot even be established
  which process owns the conversation. It previously assumed the sandbox was
  gone in all three cases.
- **A private Store item shared with your group is in your Library.** Skills,
  plugins and agent templates shared through a grant were missing from the
  Library (and from `show`/`add`/`remove`) even though the Store itself served
  them.
- **Paging the Library survives a whole section emptying out.** When every row
  of a section disappeared between pages, the sections after it could stop
  being delivered.
- **An instance with more than a thousand skills, plugins or agent templates
  of one kind sees all of them.** The Library listed only the first page the
  store returns, so the rest were missing from the page, from `agnes library
  list`, and from `show`/`add`/`remove`, which reported them as not found.
- **Restoring a conversation while it is being permanently deleted keeps its
  messages too.** On the DuckDB backend the transcript could already be gone
  by the time the delete refused itself; archive, restore and delete are now
  serialized so the conversation survives whole.
- **Paging the Library keeps up with a row that is renamed mid-traversal.**
  Under a sort, a row renamed between pages moved the page boundary with it
  and the rows in between were never delivered.
- **A slow instance-id repair is no longer overtaken.** A repair that took
  more than a couple of seconds could have its lock broken by another
  starter, which then published a second id for the same instance.
- **CLI commands handle ids with awkward characters.** `agnes library
  show|add|remove|upload` and the per-conversation `agnes chat sessions`
  commands put the id straight into the request URL, so a collection or
  conversation id containing a space, `/`, `?` or `#` failed or reached the
  wrong endpoint — the MCP tools for the same actions already escaped it.
- **Restoring a conversation while it is being permanently deleted now wins.**
  The "archived only" condition is applied by the delete itself, so a restore
  arriving during the sandbox teardown means the delete refuses instead of
  erasing a live conversation.
- **A conversation whose sandbox could not be stopped is no longer deleted.**
  The delete answers a typed, retryable refusal and keeps the conversation,
  which is the only way an operator can still find that sandbox.
- **`GET /api/me` no longer advertises chat when chat is off or ungranted.**
  `features.can_chat` was always true; it now comes from the same gate the
  web chrome uses.
- **A conversations page is now one page of work**, not a scan of the whole
  history, and a paging token from "all conversations" can no longer be used
  to continue the live-only or archived-only list (it says so instead).
- **A memory domain's detail no longer shows other people's personal notes.**
  Reaching a domain is a domain-level grant, but a personal item inside it
  belongs to whoever contributed it; both the domain page's API and the new
  Library detail now apply the same per-item rule the memory browse already
  applied (admins, as ever, see everything).
- **Paging the Library no longer repeats or loses rows** when something is
  added, removed or installed between pages. The continuation token is now a
  position in the list rather than a row count, and it belongs to the search
  and filters it was issued for — reusing it with different ones says so
  instead of quietly paging a different list.
- **A conversation's transcript can no longer be cut short by another
  conversation's paging token.** A cursor (or `after_id`) from a different
  conversation resolved that conversation's position and silently dropped
  the older half of the transcript it was used on; a cursor now belongs to
  one conversation and anything else answers `invalid_cursor`.
- **Paging the conversations list no longer repeats or loses rows when the
  list reorders.** Pinning a conversation, or receiving an answer in one,
  while paging used to hand back a row the previous page had already shown.
- **`agnes library upload` streams the file** instead of reading all of it
  into memory first, so a large artifact no longer costs its own size in RAM.
- **`GET /api/me` always tells a client where to open this instance.**
  `instance.web_url` was empty unless an operator had configured a public
  URL; it now falls back to the address the request itself came in on.
- **Two replicas starting at once cannot give one instance two identities**,
  including on storage that does not support hard links (the fallback used
  when publishing the id file was last-writer-wins) and including when both
  are repairing the same leftover empty file at the same time.
- **An interrupted first boot can no longer leave this instance without an
  identity.** The instance id file was created and only then written to, so a
  crash in between left an empty file that every later start read as an empty
  id — identity and Library responses stayed broken until someone deleted it
  by hand. The id is now written in full before it takes its final name, and
  an empty file left by an older build repairs itself on the next start.
- **"More rows" now prints a command that actually continues the same list.**
  The continuation for a filtered or searched page carried only the cursor,
  so running it paged the unfiltered list instead; it now repeats every
  option that shaped the page (`agnes chat sessions` likewise keeps
  `--archived`/`--all`/`--limit`).
- **`agnes auth logout` now really revokes the server-side token.** The
  revocation request was sent after the local credential was cleared and
  therefore carried no credential of its own, so it always failed and the
  token stayed usable until it expired. It now authenticates with the token
  being revoked, and a refused revocation is still reported as
  `server_token_revoked: false` rather than claimed as success.
- **A conversation longer than 500 messages exports in full.** `agnes chat
  transcript` (and any paged read of a conversation's messages) stopped at
  the first 500 messages while reporting itself complete. Paging a long conversation
  now also costs one read per page instead of re-reading the whole thread
  for every page.
- **A corrupted paging cursor is refused instead of silently becoming a
  different page.** Junk characters were discarded during decoding, so a
  damaged cursor could decode to a valid offset; it now answers
  `invalid_cursor`.
- **An overwritten download keeps the file's own permissions** — a private
  (0600) or executable (0755) destination came back with default
  permissions after `--force`.
- **A failed download no longer destroys the file it was replacing.** `agnes
  chat sessions files download --force` (and every other streamed download)
  wrote straight into the destination, so a connection dropped mid-transfer
  left a partial file where a complete one had been. The stream now lands
  beside the destination and replaces it only once the whole file arrived.
- **A rejected credential on a download says so.** A 401 during a streamed
  download reported a generic failure instead of the shared
  `not_signed_in` / `credential_expired` / `credential_rejected` vocabulary
  every other command uses.
- **"Permanently delete an archived conversation only" is now enforced by the
  server.** `agnes chat sessions delete --permanent` checked the archived
  state in a separate request, so a conversation restored from another client
  in between was still erased. The delete request now carries that condition
  and the server refuses a live conversation with a typed `not_archived`
  answer. The web Chats page's own Delete is unchanged — it deliberately
  offers permanent delete on live conversations behind its confirmation.
- **`GET /api/library/{kind}/{item_id}` no longer fails, or over-answers, for
  an agent-scoped session.** Skill, plugin, agent-template, recipe and
  hosted-app rows an agent could see returned a 500 on `show` (their detail
  builders are owner-oriented and expect a full user record), and a builder
  that re-derives access from that owner identity could have answered beyond
  the agent's own scope. The detail model is now withheld (`detail: null`)
  for those kinds when the caller is an agent-scoped run; the row and its
  access block still answer in full, from the agent's own scope.
- **Hardening: an agent-scoped Personal Access Token (PAT) is now correctly
  classified as an agent credential everywhere, not silently read back as a
  full-authority session.** `generated_for.credential` (and every other
  `classify_credential` consumer) previously misread a durable agent PAT as
  a regular session — the widest authority any credential holds — because
  nothing stamped its kind onto the resolved user. No route accepted agent
  PATs before this change, so this was latent, not exploitable; it is fixed
  now so it stays correct as new routes (including the Library) are added.

### Internal
- The Library page model moved to `app/library_model.py::build_library_model`,
  which takes an explicit `AuthContext` (credential kind, principal, feature
  flags); the page route and the API are both callers, and a parity test
  asserts they show the same rows for the same user.
- `clients/shared/vocabulary.json` holds the chrome strings the web and the
  desktop share, checked against the rendered pages.
