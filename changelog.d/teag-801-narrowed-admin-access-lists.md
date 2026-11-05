### Fixed
- **A narrowed admin credential no longer lists other people's private collections in collection mode.** On a
  `surface='stack'` credential (the `agnes init` PAT, MCP connectors, the web-chat sandbox) the grant picker
  (`GET /api/admin/access/resources/{resource_type}/search`), the collection and file blocks of
  `GET /api/admin/access-overview`, `GET /api/graph/corrections`, `GET /api/graph/ingest-runs`, the SharePoint
  connection's `facts-graph-counts` and the agent reach and panel (`GET /api/v1/agents/{agent_id}/reach`,
  `/panel`) now show only what the credential reaches, as they already did in SharePoint document mode. A
  browser session and a full-surface PAT see the same lists as before, unless the admin's collection reach is
  narrowed by the elevation pause (with `admin_pause_covers_reads` on) or by super-admin mode; complete grant
  management needs one of those.
