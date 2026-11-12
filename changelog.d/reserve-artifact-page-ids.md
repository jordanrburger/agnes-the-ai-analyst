### Added
- **Publish interlinked artifact pages once each.** Reserve page ids up front with
  `agnes artifact page reserve-ids` (MCP `artifact_page_reserve_ids`,
  `POST /api/artifacts/{id}/pages/reserved-ids`), write the `agnes-page:` links with them, and
  create each page with `--page-id`. A set of pages that link to each other no longer needs two
  versions per page against the daily publication limit, and readers no longer see empty stub
  pages in between. Up to 100 ids per call; an unused id needs no cleanup.
