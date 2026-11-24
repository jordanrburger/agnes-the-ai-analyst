### Added
- **A data package can show a quality report from your own tool.** An
  operator's quality tool sends one `quality-report/v1` document per package
  (`PUT /api/admin/data-packages/{id}/quality-report`, or
  `agnes admin data-package quality-report-set`), and the package page shows
  its score and grade in the facts under the title with a summary on hover, a
  section with what limits the score, what would raise it and the breakdown,
  and each table's score in the table list. The product only stores and shows
  the report: text is shown as plain text, links only when `https`, and an
  older measurement than the stored one is refused. `agnes library show` and
  the MCP `library_show` tool include the score, grade and main notice.
  Postgres only. See [Finding data](/documentation/finding-data).
