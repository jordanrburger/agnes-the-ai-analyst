### Internal
- Added a typed `GET /api/mcp/passthrough/sources/{source_id}` read endpoint
  mirroring `source_detail_payload` — the data the `/connections/{id}` page
  already renders server-side — as groundwork for its React rewrite.
