### Internal
- Added two typed detail-read endpoints, `GET /api/catalog/tables/{table_id}`
  and `GET /api/data-packages/{slug}/detail`, giving the `/catalog/t/{id}`
  and `/catalog/p/{slug}` pages a JSON contract ahead of their SPA migration
  (#3132). Same RBAC as the Jinja routes they back; no behavior change on
  either page.
