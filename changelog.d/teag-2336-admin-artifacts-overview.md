### Added
- **Admin > Activity > Artifacts shows how artifacts are used, exposed and
  rendered.** Six tabs (Attention, Usage, Exposure, Live data, Reading,
  Services) over a 7, 30 or 90 day window, computed from Postgres; every
  number says what it counts and when it was read, and a gap reads "not
  measured". Admins see owners, sizes, states and counts, never content; a
  title only where Artifact handover shows it. Two new actions, each with a
  reason: turn off one artifact's public link (the old link and its link
  words stop working; the owner is notified and can turn a new public link
  on) and retry failed previews (at most 500 at a time). The attention
  conditions also show in Needs fixing on the admin overview. The same
  numbers: `agnes admin artifacts overview`, `public-link-off`,
  `previews-retry` and the MCP tools `admin_artifacts_overview`,
  `admin_artifacts_public_link_off`, `admin_artifacts_previews_retry`. See
  the admin guide, "After setup: keep an eye on things".

### Fixed
- **Audit rows say again which surface made them.** Web, CLI and MCP
  requests wrote `client_kind` as empty because the value set during sign-in
  was lost before the request's own audit row; they now record `web`, `cli`
  or `mcp`, and MCP tool calls that reach the API are recorded as `mcp`.
  Rows written before this release stay empty and show as Unknown.
