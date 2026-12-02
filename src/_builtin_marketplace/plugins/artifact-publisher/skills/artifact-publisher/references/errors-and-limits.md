# Errors and limits

## Where the error is

- **Management API** (`/api/artifacts…`, `/api/design-systems…`): the
  error object is usually under `detail`:
  `{"detail": {"error": "<code>", "message": "...", "hint": "..."}}`. Some
  codes add fields (an `audience_exceeded` names the uncovered groups,
  `invalid_queries` lists per-query findings). Request-validation failures
  (a wrong field type) are FastAPI's own `422` with a `detail` list instead.
  The CLI prints `Error: <message> (HTTP <status>)`, any `  hint: <hint>`
  and each finding as `  <name>: <reason>` on stderr and exits 1; with
  `--json` it prints the `detail` object plus `status` as JSON on stdout
  (a FastAPI `detail` list becomes `{"error": "invalid_request", "message",
  "errors"}`) and exits 1.
- **MCP tools** raise an error whose message ends with that `detail` as
  JSON — read the `error` code and `hint` from it.
- **Reader host** (`/p/…`): JSON errors are top-level
  (`{"error", "message", "hint"}`). A sign-in or password challenge is
  negotiated: a browser gets a page, a Markdown/JSON client gets
  instructions or `401 password_required`.

A missing artifact, or one you may not see, is `404 artifact_not_found` on
the management API and `404 not_found` elsewhere — the same answer either
way, so existence never leaks. Handle both codes.

## Codes

| Code | HTTP | Meaning | What to do |
|---|---|---|---|
| `artifact_not_found` / `not_found` | 404 | No such artifact, version or thread, or you cannot see it | Public link: read via the reader host. Otherwise ask for access. |
| `insufficient_level` | 403 | You can see it but not do this (publish without Editor, comment while limited to Commenters, moderate someone else's comment) | Comment instead of publishing; ask for the role you need. |
| `finalized` | 409 | Status is `final` | Tell the user; an Editor may set `status="draft"` on request. |
| `artifact_status_disabled` | 409 | The instance does not use Draft/Final status or valid-until dates | Leave out `status`, `expires_at` and the reminder fields, a `draft`/`final` filter and `final`/`expiry` webhook or watch events; tell the user. |
| `invalid_state` | 409 | Wrong state for this call (for example trashed) | Restore it first, or stop. |
| `retention_full` | 409 | Version cap reached | Document: ask first, delete enough old versions to fall below the limit, or ask an admin to raise it in Server config. Page: ask an admin to raise it in Server config. |
| `quota_exceeded` | 429 | A per-day or per-hour counter is spent | Retry after the UTC day/hour rolls over. For the daily version limit an admin can also raise it in Server config. |
| `too_large` | 413 | Built HTML over the size cap, or a diff side over its cap | Reference `/_static/` libraries instead of inlining; shrink images; or ask an admin to raise `artifacts.limits.max_html_bytes` in Server config. |
| `invalid_content` | 400 | Neither or both of `html`/`markdown`, empty content, a summary or keyword over its limit, or a password under 8 characters | Fix the payload; ask the user for a longer password. |
| `build_failed` | 422 | The document could not be built | Check the HTML/Markdown is well-formed. |
| `design_system_invalid` | 422 | `design_system` is not `<ref>@<n>`, or names a missing system/version | Resolve it with `design_system_get`. |
| `anchor_not_found` | 422 | A passage comment's quote is not in that version's rendered text | Copy the quote from the rendered page, and pass the right `version`. |
| `invalid_queries` | 422 | The live-data bundle does not validate (per-query findings) | Fix each named query; see `artifact-live-data`. |
| `row_cap_exceeded` | 422 | Shared data: a new or changed query returns more rows than its row cap (publish refused); or, at read time, a query or filtered run over its cap shows nothing | Aggregate in SQL, add a date parameter, write a top list as `ORDER BY … LIMIT N`, or build a hosted data App; see `artifact-live-data`. |
| `result_too_large` | 413 | The result reached the byte limit (5 MiB by default) before it was complete | Return fewer columns, aggregate, or add a reader filter. |
| `password_requires_public_link` | 409 | A password on a non-public artifact | Make it public first (ask), or skip the password. |
| `password_required` / `password_wrong` | 401 / 403 | Reader host: locked public link | Send `X-Artifact-Password` with the password the user gave you. |
| `external_access_denied` | 403 | The instance does not allow public links | Keep it `instance`; share with people instead. |
| `audience_exceeded` | 409 | `shared` live data: the backing service account may not serve everyone the artifact is shared with | Narrow the sharing, pick another account, or ask an admin to widen its audience. With `reason: "reader"` only this caller is refused: ask the artifact's owner; where live data decided per person is on, an admin can allow that person the data in Share, for their own browser only. |
| `identity_cannot_read` | 409 | `shared` live data: the backing service account cannot read a table the queries use, or a query names a table that is not in the table catalog; `tables` names them | Ask an admin to give the account access to those tables, or to register a table marked `(not in the table catalog)`; or pick another account. |
| `viewer_data_author_not_approved` | 403 | Switching to `viewer` live data without being an approved live-data author | Ask an admin to add the user to "Artifact live-data authors". |
| `refresh_too_soon` | 429 | Inside the refresh cadence; `next_allowed_at` says when | Wait; show the existing snapshot. |
| `base_not_head` | 409 | `artifact_update` (with the default `require_head=True`): `base_version` is no longer the latest version; `head_version` names the current head | Re-read that head, re-apply your change on it, publish against it. Never re-send the same call. |
| `storage_failed` | 503 | The object store refused the upload; nothing was published | Retry once. |
| `storage_unavailable` | 503 | The object store cannot be reached or read right now; nothing changed | Retry once later; if it persists, tell the user an admin should check `artifacts_store` in health. |
| `queries_unavailable` | 503 | `artifact_update` without `queries` inherits the base version's bundle, and the object store could not return it; nothing was published | Retry once, or send the version's `queries` bundle. |
| `requires_postgres_backend` | 501 | Artifacts is not available on this instance | Tell the user; do not retry. |

## Limits (instance defaults; admins can change them)

| What | Default |
|---|---|
| Built HTML per version | 30 MiB by default (`artifacts.limits.max_html_bytes`, an admin can change it in Server config from 1 to 100 MiB) |
| Versions kept per artifact | 9999 by default, `artifacts.limits.max_live_versions` (a publish at the cap is refused; an admin can raise it in Server config) |
| Versions published per Editor per artifact per UTC day | 200 (`artifacts.limits.max_versions_per_day`, an admin can raise it in Server config) |
| Comments and replies per person per artifact per UTC hour | 100 |
| Document comment / passage comment or reply / comment title | 200 KB / 10,000 characters / 200 characters |
| Diff input per side | 2 MB |
| Markdown exports per artifact per client per hour | 20 |
| Title / version note / summary | 500 / 500 / 2000 characters |
| Keywords per version | 20, each up to 40 characters |
| Private tags per artifact | 20, each 1-40 characters |
| Change webhooks per artifact | 5 |
| Watch channels per user | 20 |
| Reader parameters per SQL query | 20 (`artifacts.limits.max_parameters_per_query`, an admin can raise it to 100; a certified query keeps 20) |

Live-data limits are in the `artifact-live-data` skill; design-system
limits in `design-systems.md`.

## Knowledge spaces

- `404 artifact_knowledge_spaces_disabled`: Pages, Spaces,
  knowledge bundles and agent content editing grants are unavailable. Respect
  the existing rollout gate; do not retry or enable it yourself.
- `409 base_not_head` on a Page publish refers to that Page's version, not
  the Home Page's history. Re-read the Page and reapply against its current
  base. There is no page override; content-grant agents also cannot use
  `require_head=False` on Home Page updates.
- A content editing grant alone supplies neither read access nor Editor
  authority for settings, sharing, space management or moderation. Do
  not retry a denied operation through another surface or self-grant access.
  Only the human Artifact owner manages agent content grants.

- `409 upload_in_progress` or `409 asset_deleting` on an upload: wait a moment and
  send the same file again.
- `409 asset_not_ready` on a delete: the file is still being uploaded; delete
  it once `artifact_asset_get` shows it ready. `409 asset_in_use`: a revision
  still references the file, older retained revisions included. Removing it
  from the current Page alone does not free it, so tell the user.
- `asset_quota_exceeded` or `asset_count_exceeded`: the artifact is at its
  file caps. Check `artifact_asset_list` and tell the user; an admin changes
  the caps. A conversion that would pass them leaves the Page as it was.
- A publish refused because the content references an asset that is not
  stored or not ready: upload the file first, then publish again.
- `409 section_conflict` on a section edit: read the section again and
  reapply; do not resend the old text.
- `422 edited_projection` on import: a readable file in the ZIP was changed;
  the error names them. Export again or put the files back.
- `422 archive_invalid` on import: the ZIP is damaged or passes a limit of this
  instance; a new export does not fix a limit, so report the message.
- `export_too_large`: the artifact passes the size cap; try `--scope current`.
- `403 principal_not_supported` on an import: imports need a person's
  credential, so ask the user to run it.

## Published space reader and curation

- `404 artifact_space_reader_disabled`: the nested default-off reader
  rollout is unavailable. Respect it; do not enable switches for authoring.
- `409 space_curation_conflict`: either token is stale or current access
  cannot curate the complete membership. Re-read curation, reconcile, and
  reapply both tokens. Never remove unavailable members to force a save.
- `409 space_index_too_large`: the effective index supports at most 1000
  memberships. No partial index was silently published. Individual index
  reads expose at most 100 visible items (default 50), with `next_offset`.
- An explicit reader `?representation=markdown` on an authored space
  returns 404: use its ordinary authored read/export, or the main-origin
  effective-index operation under that caller's independent access.
