### Added
- **An instance can mirror its issue reports to an external support tracker and
  apply that tracker's changes back.** New `support` block in `instance.yaml`
  (`intake_url`, `cutover_at`, `retry_interval`) plus two environment-only
  secrets, `AGNES_SUPPORT_INTAKE_SECRET` (this instance to the tracker) and
  `AGNES_SUPPORT_PUSH_SECRET` (the tracker to this instance). Configure none of
  it and the feature is absent. Vendor-neutral throughout: Agnes talks to a
  configured endpoint and knows nothing about what is behind it.
- **`POST /api/support/changes`** receives a status, category and public-comment
  snapshot from that tracker and applies it before answering 200. Authenticated
  by the push secret alone — never a session or PAT — and 503 when no secret is
  configured. A snapshot older than the one already applied is ignored, comments
  are deduplicated on the tracker's own comment id, and `author_kind` is taken
  verbatim rather than re-derived.

### Changed
- **`external_category` replaces `kind` as what a reporter sees on their report**
  once a tracker has classified it. Null renders as nothing rather than as a
  default, because "nobody has triaged this yet" is not a category.

### Removed
- **BREAKING** Resolving a report that a support tracker owns now answers
  `409 externally_managed` on `POST /api/admin/issues/{id}/resolve`, `agnes admin
  issue resolve` and the `issue_resolve` MCP tool, and the Resolve box is hidden
  for it in `/admin/issues`. That tracker is the system of record for such a
  report's status, and a local resolution was silently reverted by the next
  inbound push. Reports on an instance with no tracker configured, filed before
  the cutover, or whose filing has not landed yet resolve locally exactly as
  before.
