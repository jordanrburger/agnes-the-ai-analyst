# Publications — Design

**Date:** 2026-09-15
**Status:** Draft for review
**Verified against:** `0.101.0` (HEAD `040d0e0c4`), Alembic head `0121_agent_runs`
**Decided in:** [#2502](https://github.com/keboola/agnes-the-ai-analyst/issues/2502) (product decisions 1–9, second opinion folded in)
**Source product:** KBC Artifact Hub `v0.20` (`padak/kbc_ai_artifact`) — the behaviour being ported

## 1. Context & goal

A **publication** is a self-contained HTML or Markdown document that a user or
an agent publishes from Agnes and that other people read at a stable link,
comment on inline, and improve through proposed versions. The KBC Artifact Hub
implements all of this today as a separate single-instance app authenticated
by Keboola Storage tokens and persisted as Keboola Storage Files. This spec
ports it into Agnes with two structural changes:

1. Identity is Agnes identity: users, groups, agent principals, PATs, Admin.
2. Bytes live in the S3-compatible object store; metadata in Postgres. The api
   role holds no publication state on disk, so it scales horizontally.

Everything the Hub does in wave 1 (#2502 decision 6) is in scope here.
**Non-goals (v1):** webhooks and view statistics (wave 2), "Save to Library"
and link extraction (wave 2), git import, Obsidian vault export, migration of
Hub data (#2502 decision 7).

The nine product decisions in #2502 are binding; this document does not
re-argue them. Where it adds detail, it says so.

## 2. Vocabulary

| Term | Meaning |
|---|---|
| publication | The logical document: identity, owner, settings, version history. UI noun "Publication"; wire name `publication`. |
| version | One immutable built document (`index.html`) plus optional retained source, numbered per publication, `live` or `proposed`. |
| head | The version `/p/{share_id}` serves: the newest live one (`head_mode=latest`) or a pinned one. |
| proposal | A `proposed` version submitted by someone without `manage`; visible to the owner, `manage` grantees and its author until promoted or rejected. |
| share id | The unguessable public identifier in every reader URL; rotatable. The internal `id` never appears in reader URLs. |
| guest | A person without an Agnes account reading and commenting on one publication through an invitation. |
| design system | A versioned bundle of design tokens, role aliases, guidance and components that agents apply when authoring a publication. |
| chat artifact / library artifact | Existing Agnes concepts, unchanged. "Publish" is the verb that turns one into a publication. |

## 3. Architecture overview

```
                 main origin (agnes.example.com)              publications host (hub.agnes.example.com)
                 ──────────────────────────────               ────────────────────────────────────────
 web UI  ──►  /publications, /publications/{id}                /p/{share_id}[/raw|/source|/meta|/live|
 CLI/MCP ──►  /api/publications/**, /api/design-systems/**      /v/{n}|/versions|/diff|/comments|/review|
 chat/Library "Publish" ──► POST /api/publications              /export/markdown|/unlock|/guest]
                                                               /ds, /ds/{ref}/**, /context, /llms.txt,
              /publications/handoff  ── one-time code ──►      /_handoff, /_static/** (vendored libs)
                     │                                              │
                     ▼                                              ▼
              api role: PublicationsService ◄────────────── PublicationsHostMiddleware (Host → routes)
                     │                    │
              Postgres (metadata)    ObjectStore (S3-compatible bucket, blobs)
                     │
              worker: blob delete, GC/reconcile, reserved-upload expiry (daily + on demand)
```

Two hosts, one process. The api role answers both; a pure-ASGI middleware
(mirroring `app/data_apps_subdomain.py`) recognises the configured
publications host and dispatches to the reader router, which has **no access
to the main-origin session cookie by construction** (different host, host-only
cookies) and its own, stricter security-header policy (§8).

## 4. Domain model and invariants

**Publication states:** `draft` → `final` (freeze; owner can reopen) ; any →
`trashed` (soft delete, reader URLs 404, restorable) → purged (rows and blobs
gone). `final` refuses new versions, comments and content updates for
everyone including the owner; settings that do not touch content (sharing,
password, rotation, trash) stay allowed.

**Version states:** `reserved` (row exists, blob upload in flight) → `live` |
`proposed` → (`proposed` → `live` on promote) ; `proposed` → deleted on reject
or withdraw ; `live` → deleted on owner delete (never the head, never a pinned
version, never the only live version). `reserved` rows older than the upload
grace period are expired by the worker and their number stays consumed.

**Invariants** (each has a test):

- Version numbers are allocated by `UPDATE publications SET next_version =
  next_version + 1 RETURNING` inside the submitting transaction; a number is
  never reused, gaps are normal.
- Exactly one head: `head_version` always references a `live` version of the
  same publication (deferred FK + trigger-free check in the service; the
  promote/delete transactions recompute it).
- A `proposed` version is never served by any reader route except `/v/{n}` to
  a caller allowed to see it.
- A publication in `trashed` or with `visibility=instance` never answers on a
  reader route without an authorised viewer session.
- Every reader response carries the §8 header set; a test enumerates the
  reader router and asserts it.
- Retention never evicts the head, a pinned version, a version referenced by
  an open comment thread, or any version of a `final` publication; when the
  cap is reached the write is rejected with `409 retention_full` and a hint.

## 5. Data model (Postgres-only, Alembic `0122_publications`)

All tables are new, PG-only per the A3 ratchet; the repos are
`src/repositories/publications_pg.py`, `publication_comments_pg.py`,
`design_systems_pg.py` registered with the `PG` backend only. A DuckDB
app-state instance gets the typed `501 requires_postgres_backend`.

```
publications
  id                  text pk            token_urlsafe(18)
  share_id            text unique        token_urlsafe(18); rotated by rotate-link
  owner_user_id       text fk users
  created_by_agent_id text null          agent principal that created it (audit)
  created_by_context  jsonb null         delegation context snapshot
  title               text
  visibility          text               'instance' | 'public'
  instance_audience   text               'everyone' | 'shared'   (instance mode only)
  password_hash       text null          bcrypt via app.auth.providers.password helpers
  password_epoch      int                bumped on set/clear; invalidates unlock grants
  status              text               'draft' | 'final' | 'trashed'
  trashed_at          timestamptz null
  head_mode           text               'latest' | 'pinned'
  head_version        int null           fk (id, number) → publication_versions
  next_version        int                monotonic allocator, starts at 1
  accept_versions_mode text              'off' | 'anyone' | 'shared'
  comments_mode       text               'anyone' | 'shared' | 'off'
  reader_menu         bool
  design_system_ref   text null          "<ds_id>@<n>" provenance of the head (denormalised)
  created_at, updated_at timestamptz

publication_versions
  publication_id      text fk (cascade)
  number              int                pk (publication_id, number)
  state               text               'reserved' | 'live' | 'proposed'
  author_user_id      text null
  author_guest_id     text null          (never both; proposals by guests are not allowed → always null in v1)
  author_agent_id     text null
  title               text
  note                text null          ≤ 500 chars
  base_version        int null           informational; drives "outdated"
  source_type         text               'html' | 'markdown'
  html_key            text               object key of the built document
  source_key          text null          object key of the retained source (markdown or original html)
  html_bytes, source_bytes bigint
  html_sha256         text
  design_system_ref   text null
  reserved_at, finalized_at timestamptz

publication_grants                      levels above plain read
  publication_id      text fk (cascade)
  group_id            text fk user_groups
  level               text               'contribute' | 'manage'
  pk (publication_id, group_id)

publication_comment_threads
  id                  text pk
  publication_id      text fk (cascade)
  version_number      int                the version the anchor was made on
  selector            jsonb              {exact, prefix, suffix} (W3C TextQuoteSelector)
  body                text
  author_user_id / author_guest_id text null
  resolved            bool, resolved_by text null, resolved_at timestamptz null
  created_at timestamptz

publication_comment_replies
  id text pk, thread_id fk (cascade), body text, author_user_id / author_guest_id, created_at

publication_invitations
  id text pk, publication_id fk (cascade), name text, secret_hash text,
  created_by text, expires_at timestamptz, revoked_at timestamptz null, last_used_at

publication_counters                    quotas (§16)
  scope text, key text, bucket text, value int   pk (scope, key, bucket)

publication_blob_deletions              durable deletion outbox
  id text pk, object_key text, publication_id text null, requested_at, attempts int, last_error text null, done_at null

design_systems
  id text pk ('ds_' + token_urlsafe(18)), slug text unique, name, description,
  owner_user_id, forked_from jsonb null, next_version int, head_version int,
  created_at, updated_at
design_system_versions
  design_system_id fk (cascade), number int pk-with-parent, bundle_key text (object key),
  bundle_sha256, bundle_bytes, author_user_id, created_at
```

Grants: plain **read** for `instance/shared` publications is the ordinary
`resource_grants(resource_type='publication', resource_id=<id>)` row, so
`/admin/access`, the `Everyone` scope and the existing Share dialog work
unchanged. `contribute` and `manage` live in `publication_grants`; effective
level = max(read from `resource_grants`, level from `publication_grants`),
and writing a `publication_grants` row also ensures the read grant exists.
`ResourceType.PUBLICATION` and `ResourceType.DESIGN_SYSTEM` are added to
`app/resource_types.py` with `ResourceTypeSpec` + `list_blocks`, and to
`library_sharing._OWNER_RESOLVERS` so the owner-scoped Share API applies.

Object keys: `publications/{publication_id}/v{n}/index.html`,
`publications/{publication_id}/v{n}/source.{md|html}`,
`design-systems/{ds_id}/v{n}/bundle.json`, all under
`publications.object_store.prefix`.

## 6. Storage protocol

`ObjectStore` gains two methods, both implemented on `S3ObjectStore` and
covered by the existing monkeypatched-boto3 tests: `list_keys(prefix) ->
Iterator[str]` (paginated) and `iter_bytes(key, chunk_size) ->
Iterator[bytes]` (streaming GET). Nothing else in the client changes; the
HMAC-key/S3-interop model is untouched (#2502 decision 5).

**Publish / submit (two-phase):**

1. Build the document (§9) in memory, enforce size caps, compute sha256.
2. Transaction A: allocate the number, insert the version row as `reserved`
   with the object keys it will use, charge the quota counters.
3. Upload `index.html` (and the source) with `put_bytes(key, data, md5)`.
4. Transaction B: mark the version `live` or `proposed`, update `head_version`
   when live and `head_mode=latest`, set `finalized_at`.
5. On any failure after A: try to delete the uploaded objects and delete the
   row; if that fails the row stays `reserved` and the worker's expiry job
   (grace period `publications.upload_grace_seconds`, default 900) deletes
   row and objects.

**Delete / purge:** one transaction removes access (row delete with cascade)
and inserts one `publication_blob_deletions` row per object key. The worker
drains the outbox with idempotent `delete_object`, retrying with backoff and
keeping failures visible in `/admin` telemetry. Trash keeps rows and blobs.

**Reconcile (daily worker job, leased):** `list_keys(prefix)` against the
union of keys referenced by rows and by the outbox; unknown objects older
than the grace period are deleted and counted; referenced keys missing from
the bucket are reported as `publication.blob_missing` (never silently
re-created). The job is registered in `services/scheduler/__main__.py`
next to `data-app-tables-compact`.

**Serving:** reader routes stream `iter_bytes` through a `StreamingResponse`
with bounded chunk size, a per-process concurrency semaphore
(`publications.max_concurrent_streams`, default 32) and cancellation on
client disconnect; storage reads run in a thread so the event loop is never
blocked. Presigned URLs (`presign_get`, TTL 120 s) are used only for
`Content-Disposition: attachment` downloads (`/raw?download=1`,
`/export/markdown`), never for inline HTML.

## 7. Authorization

Actors: **anonymous** (link holder), **guest** (invitation), **viewer**
(signed-in, read), **contributor**, **manager**, **owner**, **Admin**.
Restricted principals (`AgentPrincipal`, `SessionPrincipal`,
`DataAppViewerPrincipal`) act with the authority of the human they are
scoped to and never gain Admin.

| Action | anon | guest | viewer | contributor | manager | owner | Admin |
|---|---|---|---|---|---|---|---|
| read public publication (+password) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| read instance publication | – | ✓ (own invitation) | ✓ | ✓ | ✓ | ✓ | ✓ |
| read a proposal | – | – | – | own only | ✓ | ✓ | ✓ |
| comment / reply (`comments_mode=anyone`) | – | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| comment / reply (`comments_mode=shared`) | – | ✓ | – | ✓ | ✓ | ✓ | ✓ |
| resolve / delete thread | – | own | own | own | ✓ | ✓ | ✓ |
| submit version | – | – | mode `anyone`: proposal; `shared`: contributor → proposal | proposal | live | live | live |
| withdraw own proposal | – | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| promote / reject, pin head, delete version | – | – | – | – | ✓ | ✓ | ✓ |
| settings (modes, reader menu, title, final/draft) | – | – | – | – | ✓ | ✓ | ✓ |
| share (read/contribute/manage) | – | – | – | – | – | ✓ | ✓ |
| invitations create/revoke | – | – | – | – | ✓ | ✓ | ✓ |
| password set/clear, visibility → public, rotate link, purge | – | – | – | – | – | ✓ | ✓ |
| trash / restore | – | – | – | – | ✓ | ✓ | ✓ |
| transfer ownership | – | – | – | – | – | – | ✓ |

Gates: main-origin routes use `require_resource_access(ResourceType.
PUBLICATION, "{publication_id}")` for reads and a new
`require_publication_level(level)` dependency (owner / Admin short-circuit,
then `publication_grants`) for writes. A non-visible publication answers
`404`, never `403`, on the main API (existence non-leak, same rule as
`app/api/sharing.py`). Admin actions are audited with `actor_is_admin=true`.

## 8. Publications host (reader side)

**Routing.** `PublicationsHostMiddleware` (pure ASGI, before the security
headers middleware) matches `Host == publications.host`, tags the scope
(`agnes_publications_host=True`) and rewrites the path to an internal prefix
`/_pub/...` served by `app/api/publications_reader.py`. Requests to that
prefix on the main origin are refused (`404`), and any other path on the
publications host is `404`. The middleware is inert when
`publications.host` is unset.

**Reader routes** (all under the publications host):

| Route | Purpose |
|---|---|
| `GET /p/{share_id}` | head document; password form when locked; handoff redirect when `instance` and no viewer session |
| `GET /p/{share_id}/raw` | exact built HTML; `?download=1` → presigned attachment |
| `GET /p/{share_id}/source` | retained source, `text/markdown` or escaped HTML |
| `GET /p/{share_id}/meta`, `/live` | JSON; readable while password-locked (metadata only) |
| `GET /p/{share_id}/v/{n}` | one version (proposals per §7) |
| `GET /p/{share_id}/versions` | JSON or `?format=html` picker page |
| `GET /p/{share_id}/diff/{a}..{b}` | `unified` \| `json` \| `html` |
| `GET /p/{share_id}/comments` | JSON threads |
| `GET /p/{share_id}/review` | trusted review page (§8.4) |
| `GET /p/{share_id}/export/markdown` | presigned attachment or streamed conversion |
| `POST /p/{share_id}/unlock` | password → unlock grant cookie |
| `GET /p/{share_id}/guest` | who-am-I for an invitation |
| `POST /p/{share_id}/comments[/…/replies|/resolve]`, `DELETE …` | comment writes for guests and viewer sessions (same service as the main API) |
| `GET /ds`, `/ds/{ref}`, `/ds/{ref}/{versions,bundle,tokens,css,starter,guidance}` | design-system gallery and machine endpoints |
| `GET /context`, `/llms.txt`, `/health` | agent discovery, liveness |
| `GET /_handoff` | one-time code redemption (§8.2) |
| `GET /_static/{file}` | vendored Mermaid / highlight.js / reader-menu assets, immutable cache headers |

**8.1 Response policy (every reader response that carries author content).**
Set by the reader router itself, asserted by a test over the whole router:

```
Content-Security-Policy: sandbox allow-scripts allow-popups allow-downloads;
  default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline';
  img-src data: blob:; font-src data:; media-src data: blob:;
  connect-src 'none'; worker-src 'none'; frame-src 'none'; object-src 'none';
  base-uri 'none'; form-action 'none'; frame-ancestors 'none'   (the /review/frame route alone: frame-ancestors 'self')
X-Content-Type-Options: nosniff
Referrer-Policy: no-referrer
Cache-Control: private, no-store
Cross-Origin-Opener-Policy: same-origin
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=(), midi=(), display-capture=(), fullscreen=(self)
X-Robots-Tag: noindex, nofollow
Link: </context>; rel="describedby", </llms.txt>; rel="help"
```

`sandbox` without `allow-same-origin` gives every document an opaque origin:
a publication's script cannot read another publication's DOM, cookies or
storage even though they share a host; `worker-src 'none'` plus a `404` for
any `/p/**/sw.js`-shaped request blocks service workers; `connect-src 'none'`
stops exfiltration by fetch. `script-src 'self'` exists only for the two
vendored libraries on `/_static/`; self-contained HTML publications get
nothing injected (#2502 decision 9). `frame-ancestors 'none'` everywhere except the
`/review/frame` document, which only the same-host review page may embed. Non-content responses (JSON, review page,
unlock form) use the main security-header set plus `noindex`. The reader
router never authorises a request whose `Origin` is `null`; CSRF on the
reader host is the double-submit token on the review page's own forms.

**8.2 Instance sessions on the host (one-time handoff).**
1. `GET /p/{share_id}` with `visibility=instance` and no valid viewer cookie:
   the host sets a host-only nonce cookie `pub_hs` (random, 5 min) and
   redirects to `https://<main>/publications/handoff?share=<share_id>&n=<sha256(nonce)>`.
2. Main origin: ordinary session required (login redirect if absent);
   access checked (§7); a single-use code is stored in the coordination
   backend (`kv` with 60 s TTL) bound to `{user_id, share_id, nonce_hash,
   host}`; redirect to `https://<host>/_handoff?c=<code>`.
3. Host: `_handoff` redeems the code (delete-on-read), verifies
   `sha256(pub_hs cookie) == nonce_hash`, mints a viewer cookie
   `pub_session` = signed JWT (`typ="pubview"`, `sub=user_id`, `aud=host`,
   12 h) via `app/auth/jwt.py`, host-only `Secure; HttpOnly; SameSite=Lax`,
   clears `pub_hs`, redirects to the clean `/p/{share_id}` URL. Author code
   never runs before this redirect.
4. Every subsequent reader request re-checks the user's current access
   against grants (revocation takes effect immediately); the cookie only
   proves identity. Logout on the main origin does not need to reach the
   host: the 12 h ceiling plus per-request grant checks bound the exposure.
   Codes and nonces are never logged. PATs are accepted on the host as
   `Authorization: Bearer` for CLI/agents, resolved by the existing resolver.

**8.3 Password unlock and guests.** `POST /unlock` verifies against
`password_hash` under slowapi limits (`30/hour` per IP+publication,
`500/hour` per publication) and sets `pub_unlock_<share_id>` = signed JWT
(`typ="pubunlock"`, `sub=share_id`, `epoch=password_epoch`, 12 h, host-only,
`Path=/p/<share_id>`). The server validates epoch and share id on every
request, so cookie path is routing, not authorisation; rotation and password
change invalidate by construction. `X-Publication-Password` header is the
machine equivalent. Owners, managers and Admins bypass the password. Guest
invitations: secret shown once, stored hashed; the review page reads
`#invite=<id>.<secret>` from the fragment and sends `X-Publication-Guest`;
a guest may read that publication and its comments and write/resolve/delete
own threads; invitations expire (`publications.invitation_ttl_days`, default
90), are revocable, and are invalidated by link rotation.

**8.4 Review page.** `/review` is an Agnes-owned page (thread list,
composer, guest banner, version picker) that embeds the requested version
**with its scripts running** in a sandboxed `<iframe src="/p/{share_id}/review/frame?v=n">`
(`sandbox="allow-scripts"`, no `allow-same-origin`, so the frame is an opaque
origin). Charts and interactive content therefore look exactly as in normal
reading. The frame route serves the built document with §8.1 plus
`frame-ancestors 'self'` and one appended `<script src="/_static/review-helper.js">`
that captures text selections and posts `{exact, prefix, suffix}` to the
parent via `postMessage`. Trust boundary: the parent treats every message as
untrusted data (schema-validated, no HTML), keeps the guest secret and all
comment authority on its side, and the **server verifies on every thread
create that `selector.exact` occurs in the text of the referenced version**
(`422 anchor_not_found` otherwise). A malicious author script can at worst
propose a wrong quote from its own document; it cannot read the guest secret,
cannot post comments, and cannot reach the parent's DOM. Thread bodies are
rendered in the parent only, through `renderMarkdownSafe`.

**8.5 Reader menu.** The corner menu (Comment, Versions, Propose, Read as
Markdown, Share with an AI assistant, About) is available on **every**
publication, HTML and Markdown alike: the reader router appends one
`<script src="/_static/reader-menu.js" data-share="…">` tag to the streamed
head document (after the last byte, which browsers execute regardless of
where `</body>` sits). The stored object is never modified; `/raw`,
`/v/{n}?raw=1` and downloads are served byte-exact. Per-publication
`reader_menu=false` (manager+) and the instance default
`publications.reader_menu_default` turn it off. An author script may hide
the menu inside its own document; that is the author's choice and the `Link`
headers plus `/review` and `/versions` remain.

## 9. Content pipeline

Ported from the Hub's `builder.py` with the git branch removed:

- **HTML input:** stored verbatim; title from `<title>`, else first `<h1>`,
  else "Untitled". Size cap `publications.max_html_bytes` (30 MiB) checked on
  the streamed request body before any parsing (`src/file_storage.py`
  pattern).
- **Markdown input:** rendered with `markdown-it-py` (commonmark, `html=True`,
  tables, strikethrough, task lists, front matter, header anchors, linkify,
  typographer), fenced `mermaid` blocks → `<pre class="mermaid">`, wrapped in
  the Agnes page template (light/dark, `--ds-*` aware) that references
  `/_static/mermaid-<ver>.min.js` and `/_static/highlight-<ver>.min.js`.
  Pinned versions are vendored under `app/web/static/vendor/publications/`
  with a `VERSIONS` file and a test that the referenced filenames exist.
- **Source retention:** `markdown_source` (with HTML) or the Markdown itself
  is stored as the source object; `/export/markdown` returns it verbatim
  (`X-Publication-Markdown-Source: original`) or falls back to the ported
  `markdownify` conversion (`converted`).
- **Design system provenance:** optional `design_system: "<ds_id>@<n>"`
  validated to exist and readable at submit time; stored, never re-checked.

## 10. Versions, proposals, diff

- `POST /api/publications` creates the publication and version 1 (`live`).
- `POST /api/publications/{id}/versions` with content, optional `note` and
  **required** `base_version`: becomes `live` for owner/manager (head moves
  when `head_mode=latest`), `proposed` otherwise (per §7 modes). A proposal
  whose `base_version < head_version` is flagged `outdated` in listings.
- `POST …/versions/{n}/promote` (manager+) is one transaction: state →
  `live`, head recomputed, `409 stale_head` if the caller passed
  `expected_head` and it no longer matches. `DELETE …/versions/{n}`: reject
  (manager+) or withdraw (author); live versions deletable by manager+ unless
  head/pinned/only-live/referenced-by-open-thread/final.
- `PUT …/head` sets `latest` or `pinned:n` (n must be live).
- Diff (`src/publications/diff.py`, ported): Markdown when both sides have
  source, else HTML; `unified`, `json`, `html` side-by-side; `413` above
  `publications.diff_max_bytes` (2 MiB per side).
- Retention: `max_live_versions` 50, `max_proposed_versions` 50, enforced as
  `409 retention_full` per §4 (never silent eviction).

## 11. Comments

Threads bind to `(publication, version_number, selector)`. The review page
lists threads of the displayed version, and "other versions" threads in a
collapsed section; anchors are resolved client-side by the ported
TextQuoteSelector matcher, with unmatched anchors shown as *detached* rather
than dropped. Comment bodies are Markdown rendered through
`renderMarkdownSafe` in the trusted page only. Caps: 500 replies per thread,
2 MB per thread. Writes on a `final` publication → `409 finalized`; resolve
and delete stay allowed.

## 12. Design systems

Ported engine (`src/publications/tokens.py`, `designs.py`, `designkit.py`)
with these Agnes rules: owner is a user, catalogue readable by every
signed-in user and the gallery public on the host (as the Hub); versions
immutable, fork records `forked_from`; a bundle's `components[].html/css`
is validated to contain **no executable content** (`<script`, `on*=`,
`javascript:`, `<iframe`, `<object`, `expression(`) → `422
component_executable`; fonts only from the configured allowlist. Limits as
the Hub (`publications.design_systems.*`, §17). Deleting a design
system referenced by publications keeps their provenance string; the ref
simply no longer resolves.

## 13. Main-origin API

`app/api/publications.py`, `app/api/publications_comments.py`,
`app/api/design_systems.py`; every route in `src/audit_posture.py`
(§17) and, per the sync-map, mirrored in CLI and MCP.

| Method & path | Gate |
|---|---|
| `GET /api/publications` (mine + shared, `?status=`, `?q=`, `--limit`) | signed-in |
| `POST /api/publications` | signed-in (personal account) |
| `GET /api/publications/{id}` | read |
| `PATCH /api/publications/{id}` (title, modes, reader_menu, status draft/final, instance_audience) | manage |
| `PUT /api/publications/{id}/visibility` (instance/public), `PUT …/password`, `DELETE …/password`, `POST …/rotate-link`, `DELETE …/purge` | owner |
| `DELETE /api/publications/{id}` (trash), `POST …/restore` | manage |
| `POST …/versions`, `GET …/versions`, `GET …/versions/{n}`, `POST …/versions/{n}/promote`, `DELETE …/versions/{n}`, `PUT …/head`, `GET …/diff/{a}..{b}` | per §7 |
| `GET/POST …/comments`, `POST …/comments/{t}/replies`, `POST …/comments/{t}/resolve`, `DELETE …/comments/{t}` | per §7 |
| `GET/POST …/invitations`, `DELETE …/invitations/{i}` | manage |
| `GET/PUT /api/sharing/publication/{id}` (existing sharing API, level-aware) | owner |
| `POST /api/admin/publications/{id}/transfer-ownership` | Admin |
| `GET/POST /api/design-systems`, `GET/PUT/DELETE …/{ref}`, `POST …/{ref}/versions`, `POST …/{ref}/fork`, `DELETE …/{ref}/versions/{n}` | owner where mutating |
| `POST /api/chat/sessions/{chat_id}/files/publish`, `POST /api/collections/{slug}/files/{file_id}/publish` | the "Publish" actions: build from an existing chat or library artifact |

Responses carry `url`, `raw_url`, `meta_url`, `versions_url`, `review_url`
built from `publications.host`, so callers never compose reader URLs.

## 14. CLI

`cli/commands/publish.py` (typer app `agnes publish`) and
`cli/commands/design_system.py` (`agnes design-system`), 1:1 with §13 via
`cli/client.py`: `create`, `update`, `propose`, `promote`, `reject`, `list`,
`show`, `versions`, `diff`, `head`, `comments`, `comment`, `resolve`,
`share`, `visibility`, `password`, `rotate-link`, `trash`, `restore`,
`purge`, `invite`; design-system `list`, `show`, `register`, `version`,
`fork`, `delete`. Content flags: `--html FILE | --markdown FILE`,
`--markdown-source FILE`, `--title`, `--note`, `--base-version`,
`--design-system REF`. Follows `command-ux.md` (positional term, `--limit`,
`--json`, not-found hints).

## 15. MCP

Foundation tools registered once in `app/api/mcp/foundation_tools.py` and
appended to `FOUNDATION_TOOL_NAMES` (parity test covers both transports and
stdio): `publication_create`, `publication_update`, `publication_propose`,
`publication_promote`, `publication_get`, `publication_list`,
`publication_versions`, `publication_diff`, `publication_comments`,
`publication_comment`, `publication_share`, `design_system_list`,
`design_system_get`. Each tool returns the JSON of §13 including the reader
URLs. The tool descriptions carry the Hub skill's operating rules (read
meta/versions/comments before contributing, always send `markdown_source`
with HTML, always send `base_version`, stop when `final`). A marketplace
skill `publication-publisher` (SKILL.md ported from the Hub) is added to the
bundled seed marketplace so Claude Code users get it through the existing
distribution.

## 16. Quotas and rate limits

Counters in `publication_counters` (`scope` ∈ actor, publication, owner,
instance; `bucket` = UTC day or hour string), incremented with `INSERT … ON
CONFLICT DO UPDATE` inside the submitting transaction, so they are exact
under concurrency and survive restarts:

| Limit | Default | Key |
|---|---|---|
| versions per publication per actor per day | 200 | `publications.max_versions_per_day` |
| comments+replies per publication per actor per hour | 100 | `publications.max_comments_per_hour` |
| built HTML per version | 30 MiB | `publications.max_html_bytes` |
| concurrent streams per process | 32 | `publications.max_concurrent_streams` |
| exports per publication per client per hour | 20 | `publications.max_exports_per_hour` |
| invitations per publication, webhooks (wave 2) | 20, 5 | |

There are **no byte quotas** (product decision, 2026-09-15): storage growth is
made visible instead. `GET /api/admin/publications/usage` (and `agnes admin
publications usage`) reports stored bytes and version counts per owner and
for the instance from the version rows, and the `/admin` overview shows the
instance total with the bucket name; the reconcile job (§18) adds the bucket
side of the same number. Admins act on it with the ordinary tools (trash,
purge, transfer).

slowapi (`app/auth/rate_limit.py`) guards the host's `POST /unlock`,
guest verification and anonymous comment reads; all limits editable in
`/admin/server-config`.

## 17. Configuration, switches, audit, infrastructure

`instance.yaml` section (documented in `config/instance.yaml.example` and
`docs/publications.md`):

```
publications:
  enabled: false                       # switch `publications`, env AGNES_PUBLICATIONS_ENABLED, effect restart
  host: ""                             # e.g. hub.agnes.example.com — REQUIRED when enabled
  external_access: allow               # allow | deny (public links + guest invitations)
  default_visibility: instance         # instance | public
  object_store:                        # REQUIRED when enabled; same shape as distribution.object_store
    bucket: ""
    prefix: agnes/publications
    endpoint_url: ""
    region: ""
    access_key_env: AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY
    secret_key_env: AGNES_PUBLICATIONS_OBJECT_STORE_SECRET_KEY
  reader_menu_default: true
  upload_grace_seconds: 900
  invitation_ttl_days: 90
  limits:                              # §16; every key editable in /admin/server-config
    max_html_bytes: 31457280
    max_versions_per_day: 200
    max_comments_per_hour: 100
    max_live_versions: 50
    max_proposed_versions: 50
    max_concurrent_streams: 32
    max_exports_per_hour: 20
    max_invitations_per_publication: 20
    diff_max_bytes: 2097152
  design_systems:                      # Hub HUB_DS_* defaults
    max_bundle_bytes: 2097152
    max_per_owner: 20
    max_versions: 50
    max_versions_per_day: 20
    max_tokens: 5000
    max_token_depth: 16
    max_alias_depth: 32
    max_components: 100
    max_component_bytes: 65536
    max_guidance_bytes: 262144
    font_hosts: [fonts.googleapis.com]
```

Startup guard (`app/startup_guards.py`): `enabled` with an empty `host` or
bucket, or with `boto3` missing, fails startup with
`publications_misconfigured` naming the missing key; `enabled` on a DuckDB
app-state backend fails with `requires_postgres_backend`. The switch is
registered in `app/switches.py` and `docs/feature-flags.md`.

Audit (`src/audit_events.py` CATALOG + `src/audit_posture.py`): mutations
`publication.create`, `.version.submit`, `.version.promote`,
`.version.reject`, `.version.delete`, `.head.pin`, `.settings.update`,
`.visibility.update`, `.password.set`, `.password.clear`, `.link.rotate`,
`.trash`, `.restore`, `.purge`, `.comment.create`, `.comment.reply`,
`.comment.resolve`, `.comment.delete`, `.invitation.create`,
`.invitation.revoke`, `.share.update`, `.ownership.transfer`,
`design_system.create`, `.version`, `.fork`, `.delete`; reads on the main
API `publication.read` and `publication.usage` (admin); reader-host page views are declared `exempt:noise`
(counted by wave-2 statistics instead of one audit row per anonymous view —
this is the one posture choice the reviewer should confirm) and
`/_handoff` redemptions are `publication.viewer_session`.

Infrastructure (`infra/modules/customer-instance`): `google_storage_bucket`
per instance (uniform access, versioning on, 30-day soft-delete), an HMAC
key for the instance service account written to Secret Manager and exposed
through the existing `runtime_secret_env` path, `roles/storage.objectAdmin`
scoped to that bucket, and a DNS record for `publications.host` under the
existing wildcard. Local development and CI use SeaweedFS in a compose
profile (`tests/e2e/publications/`), MinIO excluded for licence reasons.

## 18. Background jobs (worker)

`app/worker/kinds.py` gains `PUBLICATION_BLOB_DELETE` (drains the outbox),
`PUBLICATION_RESERVED_EXPIRE` (upload grace), `PUBLICATION_RECONCILE`
(daily, leased via the coordination backend). All idempotent; each records
counts in the job row and emits `publication.gc` telemetry.

## 19. Web UI

- `/publications` (`base_page.html`): table of mine + shared with me, columns
  title, visibility, status, head, open comments, open proposals, updated;
  toolbar "New publication" (upload HTML/Markdown or paste Markdown) and
  "Design systems" tab.
- `/publications/{id}`: link block (copy, rotate, password), visibility and
  modes, version list with promote/reject/pin, proposals with "outdated"
  badge and diff link, sharing (existing Share dialog with a level selector
  for `publication`), invitations, trash/restore/purge; Admin sees
  "Transfer ownership".
- Chat Files panel and Library file detail: "Publish" action on `.html` /
  `.md` files, opening a small form (title, visibility, design system),
  calling the publish endpoints of §13 and returning the reader URL.
- Copy rules: "Publication(s)" only; "artifact" never for a publication; UI
  rail entry `Publications`; design tokens only, CSRF double-submit on form
  posts.

## 20. Testing

- Unit: builder (HTML/Markdown, title derivation), diff, selector matcher,
  server-side anchor verification, quota arithmetic, retention rules,
  design-system validation (executable-content corpus), reader-menu and
  review-helper append (byte-exact `/raw`).
- Repository contract tests (`tests/db_pg/test_publications_contract.py`),
  Alembic ratchet entries, `_PG_ONLY_ROUTE_EXEMPTIONS` with typed 501 proof.
- Route auth guard tests for every §13 route and the §7 matrix; 404-not-403
  non-leak test; restricted-principal tests (agent cannot exceed its human).
- Reader host: header-set test over the whole reader router; handoff flow
  (replay, wrong nonce, expired code, revoked grant mid-session); unlock
  (epoch invalidation, rotation); guest (expiry, revocation, scope).
- Storage: two-phase upload failure injection, outbox retry, reconcile with
  unknown/missing keys, concurrency semaphore, streaming cancel.
- Parity: MCP foundation tool parity, CLI↔REST coverage tests, API docs
  coverage, audit posture tests, switches registry, design-system guard.
- Browser (Playwright, e2e profile): publication A's script cannot read B's
  DOM/cookies/localStorage; service worker registration fails; review page
  select-to-comment works with guest fragment and with an author script
  that forges a selection (server rejects a quote not in the version);
  interactive charts render inside the review frame; instance handoff round
  trip.
- C4: `tests/test_c4_model.py` after adding the components and re-rendering.

## 21. Security review checklist (to sign off before merge)

1. Every reader response path carries §8.1 (test-enforced).
2. No route on the main origin serves author HTML inline.
3. Handoff code single-use, nonce-bound, 60 s, never logged; viewer cookie
   host-only; access re-checked per request.
4. Unlock and guest secrets hashed at rest; epoch invalidation on password
   change and rotation.
5. Review frame is an opaque origin; parent validates every message; the
   server verifies anchors against version text; guest secret never enters
   the frame.
6. Design-system components carry no executable content (corpus test).
7. `Origin: null` never authorised; CSRF on host forms.
8. Object keys never derived from user input; share ids from
   `token_urlsafe`; no path traversal in `/_static/`.
9. Rate counters enforced in-transaction; retention never silent; usage
   visible to admins.
10. Admin actions audited with the Admin flag.

## 22. Delivery

Wave 1 ships as one release behind `publications.enabled=false` (#2502
decision 6). The implementation plan (next document) decomposes it into
worktree-parallel tasks: (a) foundation (config, guard, migration, repos,
object-store extension, resource types, audit catalog, Terraform), (b) core
service and main API, (c) reader host, (d) content pipeline and design
systems, (e) CLI, MCP, skill, (f) web UI and Publish actions, (g) worker
jobs, (h) docs (`docs/publications.md`, `docs/feature-flags.md`,
`docs/DEPLOYMENT.md`, `ARCHITECTURE.md` + C4). Integration serialises the
migration last and runs `/agnes-review`.

## 23. Assumptions recorded here

- Reader-host page views are `exempt:noise` in audit posture (§17); if the
  vocabulary is judged wrong, they become `publication.view` with sampling.
- Proposals by guests are not allowed in v1 (`author_guest_id` on versions
  stays null); guests read and comment only.
- Invitations are not invalidated by `final`; they simply cannot write.
- "Shared with Everyone" publications appear in `/publications` under a
  separate filter, off by default.
- Usage figures count built HTML plus retained source.
