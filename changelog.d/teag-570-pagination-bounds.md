### Fixed
- **A very large `offset`, `skip` or `page` on a list endpoint answers 422
  instead of 500.** Every such query value is now capped at 2^53 - 1 (for
  example `GET /api/store/entities?skip=9223372036854775808`,
  `GET /api/marketplace/items?page=...`, `GET /auth/admin/tokens?offset=...`
  and the MCP `collection_get` tool), and `GET /api/admin/news/versions`
  refuses a `limit` outside 1-500 or a negative `offset` with 422.
