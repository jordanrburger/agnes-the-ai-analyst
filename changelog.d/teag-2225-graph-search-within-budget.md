### Fixed
- **Graph search by type finishes within the time limit on large types.** A search by type alone could time out for a
  reader who sees little of the type, mostly in SharePoint document mode, because it checked every node of the type
  one by one. It now starts from what the reader can read when that is faster. A search by type with an attribute
  filter, such as clients with status current, used to time out for every reader on a large type. It now considers
  only nodes with a readable claim carrying that value. What each reader sees is unchanged. This covers
  `POST /api/graph/search`, the `graph_search` MCP tool and `agnes graph search`.
- **Relationship reads filtered by endpoint type pick the faster plan.** In collection mode, a reader with access to
  most collections gets the earlier plan's quick answer again, and a read whose endpoint types match no relationship
  of that type answers at once instead of walking every edge. What each reader sees is unchanged. This covers
  `POST /api/graph/edges`, the `graph_edges` MCP tool and `agnes graph edges`.
