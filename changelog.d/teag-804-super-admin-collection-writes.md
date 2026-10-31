### Fixed
- **In super-admin mode a plain admin can no longer rename or delete another
  person's private collection.** `PATCH` and `DELETE /api/collections/{id}`
  (and so `agnes collections edit` / `rm` and the MCP `collection_update`
  tool) now apply the same super-admin-mode rule as reading: a plain admin
  reaches another person's collection only as a grantee, gets 404 on one
  they cannot read and 403 `collection_not_owned` on one shared with them.
  The Library collection and file pages follow the same rule and no longer
  offer Share or Manage on such a collection. Super admins, owners, and
  collections owned by a service account are unaffected.
