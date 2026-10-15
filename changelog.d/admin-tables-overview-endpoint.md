### Internal

- `GET /api/admin/tables/overview` returns, as one typed payload, what the `/admin/tables` page adds to the registry list: each table's packages, reach and last sync, plus the source project names, the connected source types, the pending semantic drafts and the switches the page branches on. It is the read model for the page's React version.
