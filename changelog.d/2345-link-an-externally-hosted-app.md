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
  by name on a linked create (`400 linked_app_has_no_runtime`).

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

### Internal
- The `external_url` scheme gate moved out of the Keboola ingest adapter into
  `src/data_apps/external_url.py`, so both writers of the column share one
  definition instead of the create path having to remember the check that used
  to live inside one connector. It now also requires a host and caps the length.
