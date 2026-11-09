### Fixed
- **In collection mode, a Knowledge Map or `graph_edges` read of one relationship type filtered by endpoint type
  finishes within the time limit again.** Such a read, for example `led` edges from people to engagements, used to
  take 30 to 90 seconds for a reader with access to only a few collections, and data-source reads (`uses`,
  `computed_from`) often ran past the limit for every reader. When the read names no node, filters by source or
  destination type, and is either a data-source relationship or comes from a reader without access to every
  collection holding edges, it now starts from the edges the reader can see. What each reader sees is unchanged.
  This covers `POST /api/graph/edges`, the `graph_edges` MCP tool and `agnes graph edges`.
