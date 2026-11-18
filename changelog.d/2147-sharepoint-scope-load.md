### Added

- `agnes admin sharepoint scope load <connection> <scope-id>` (`POST /api/admin/sharepoint/connections/{id}/scopes/load`) loads a scope on a SharePoint library the connection has never walked, without a crawl of the whole connection. It walks only that library, then the content delta lists the library once, keeps its place between pages and ingests what the connection's scopes on it cover; other libraries keep syncing meanwhile. Behind `features.sharepoint_scope_load`, off by default.
