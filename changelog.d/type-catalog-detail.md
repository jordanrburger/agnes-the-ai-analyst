### Internal
- Added two typed detail-read endpoints, `GET /api/catalog/tables/{table_id}`
  and `GET /api/data-packages/{slug}/detail`, giving the `/catalog/t/{id}`
  and `/catalog/p/{slug}` pages a JSON contract ahead of their SPA migration
  (#3132). The package detail reports `in_stack` from the stack resolver and
  `materialized` for the local copy.

### Fixed
- `GET /api/data-packages/{slug}` now answers 404 for a draft package to
  anyone but an admin, as the `/catalog/p/{slug}` page already did.
- An admin's personal access token minted with `surface='stack'` is now held
  to its stack on `GET /api/data-packages/{slug}` and the `/catalog/p/{slug}`
  page instead of reading every data package.
