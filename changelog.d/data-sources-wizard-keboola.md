### Changed
- The source-connection API now documents its responses: listing, creating and updating a connection return the `SourceConnection` shape, and `POST /api/admin/source-connections/{id}/test` returns `SourceConnectionTestResult` (`ok`, plus `project_name`, `error`, `status` or `detail` when set). `GET /api/admin/data-sources/overview` also reports `admin_uploads_shared`.

### Internal
- The React head of `/admin/data-sources` (still staged behind the classic page) gains the Add source wizard for Keboola: pick a source, connect a project or add tables from one already connected, choose tables from its buckets, then register and sync them.
