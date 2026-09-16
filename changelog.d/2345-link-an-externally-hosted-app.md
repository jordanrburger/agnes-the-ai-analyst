### Added
- **An externally hosted app can now be catalogued without speaking MCP.**
  `repo_mode='linked'` was the right primitive for "this app runs elsewhere,
  Agnes governs it" but had no create path — the only way to get one was to
  register the app as an MCP source, so a static site, dashboard, BI report or
  legacy internal tool could not enter the directory at all. `POST
  /api/data-apps` now accepts `repo_mode='linked'` with an `external_url`
  (`agnes app link <slug> <name> --url <url>`, MCP `data_app_link`). The row is
  a catalogue entry — grants, a description, a link — with no repo, container,
  secrets, git credential or idle reaping, and the hosted-only routes keep
  answering `linked_app_not_hosted`. It is `managed=false` with no
  `source_ref`, and the ingest reconciler's retire sweep is now scoped to
  `managed=true`, so a sync for some other connection can never soft-delete an
  app an operator linked by hand. `external_url` is required
  (`400 external_url_required`), must be an absolute `http(s)` URL with a host
  (`400 invalid_external_url`), and is refused on a hosted create
  (`400 external_url_requires_linked`); the hosted-runtime fields are refused
  by name on a linked create (`400 linked_app_has_no_runtime`) — refused when
  supplied at all, their own defaults included.

### Fixed
- **Documented what actually turns an MCP source into a linked-app row.** A
  source that passes `agnes admin mcp source test` produces nothing on its own;
  the projection needs an enabled `mode='materialize'` tool designated as the
  app lister (`POST /api/admin/mcp/sources/{id}/materialize` with
  `{"tool_id": …, "lister": true}`, which is what the `/admin/linked-apps`
  wizard sends). `docs/api-reference.md` now says so, including what `no
  materialize tools to run` means.
- **The bundled workspace hook no longer denies `agnes app link`.** Its
  `--url` is a third-party host by definition, and the egress scan read it as
  an outbound connection the command never makes — so every real invocation
  was refused with a message blaming a host nothing was dialling. The URL is
  now treated as data (only for that one option on that one command); the
  command still asks, like every other data-app mutation.

- **Clearing a data app's description works.** `PATCH /api/data-apps/{slug}`
  with `description: ""` (and `agnes app set-description <slug> ""` /
  `data_app_set_description`) is documented as the way to remove the text, but
  the resolver treated an empty override as *unset* and fell back to the app's
  original description — the write reported success and every surface kept
  showing the old text. Set-ness is now `IS NOT NULL`: an empty override clears
  the description, `null` still hands the column back to the ingest sync.

### Internal
- `effective_description` moved out of the two repositories (and a third,
  drifting copy inside the API serializer) into `src/data_apps/description.py`
  — a row-reading rule every reader needs, which resolving through the repo
  factory would have cost a database connection per listed app.
- The `external_url` scheme gate moved out of the Keboola ingest adapter into
  `src/data_apps/external_url.py`, so both writers of the column share one
  definition instead of the create path having to remember the check that used
  to live inside one connector. It now also caps the length and requires a real
  host: an authority that names none (`https://@/x`, `https://:443/x`,
  `https://user:pw@/x`) still has a truthy `netloc`, so the rule is `hostname`
  — plus a port that is a number in 0-65535. Port syntax only: nothing here
  dials the URL, so mirroring the browsers' own ~80-entry "bad ports" list
  would only risk refusing a port they still allow.
