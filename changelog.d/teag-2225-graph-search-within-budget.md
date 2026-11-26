### Fixed
- **Graph search by type finishes within the time limit on large types.** A search by type alone could time out for a
  reader who sees little of the type, mostly in SharePoint document mode, because it checked every node of the type
  one by one. It now starts from what the reader can read when that is faster. A search by type with an attribute
  filter, such as clients with status current, used to time out for every reader on a large type. It now considers
  only nodes with a readable claim carrying that value. Filters on typed attributes keep the previous plan. What
  each reader sees is unchanged. This covers `POST /api/graph/search`, the `graph_search` MCP tool and
  `agnes graph search`.
- **A new index on graph claims, `idx_claims_file_corpus`, keeps SharePoint-mode search fast.** The migration builds
  it at startup when the claims table has 1,000,000 rows or fewer. A larger instance skips the build and logs a
  `CREATE INDEX CONCURRENTLY` statement; until an operator runs it off-peak, a type-only search in SharePoint mode
  takes several seconds longer.
- **Relationship reads filtered by endpoint types that no relationship has answer quickly.** A read such as `uses`
  from a table, when no `uses` relationship starts at a table, used to check every visible relationship of the type
  and could take 5 to 20 seconds. It now finds there is nothing to return before it reads anything else. What each
  reader sees is unchanged. This covers `POST /api/graph/edges`, the `graph_edges` MCP tool and `agnes graph edges`.
