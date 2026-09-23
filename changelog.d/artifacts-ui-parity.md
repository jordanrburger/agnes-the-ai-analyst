### Added
- **Every Artifacts UI action is available in the CLI and MCP.** What you can
  click on `/artifacts`, an artifact's detail page, the reader host's review
  page, the design-systems page and the admin service-account audience
  dialog can now also be done with `agnes artifact …`,
  `agnes design-system …` or `agnes admin artifacts …`, and by an agent
  through the `artifact_*`, `design_system_*` and `admin_artifacts_*` MCP
  tools. New CLI commands: `agnes artifact settings` (title, draft/final,
  visibility, instance audience, accept-versions, comments, reader menu,
  readership), `agnes artifact links` (every reader link, including the
  Markdown export), `agnes design-system create` and
  `agnes design-system import-examples` (admin); `agnes artifact list --live`,
  `agnes artifact share ID` with no flags shows who it is shared with, and
  `agnes admin artifacts audience SA` with no flags shows the audience. New
  MCP tools cover settings, sharing read/remove, password, link rotation,
  trash/restore/purge, version reject/delete, head pinning, comment
  reply/resolve/delete, guest invitations, webhook list/remove, personal
  tags, design-system create/version/fork/delete/import and admin
  usage/ownership transfer; `artifact_list` gains `sort` and
  `has_live_data`, `artifact_versions` a `number`, and
  `admin_artifacts_audience` reads when given no groups. Every command and
  tool accepts an artifact id, share id or reader link. The compare dialog's
  visual side-by-side stays browser-only; the text diff is
  `agnes artifact diff` / `artifact_diff`. See `docs/artifacts.md`.
