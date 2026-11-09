### Fixed
- **Reading one node's relationships no longer scans the whole graph.** `graph_edges`, `POST /api/graph/edges`
  and `agnes graph edges` with a source or destination node, and their extension hop, now start from that node's
  own edges. Timings on a synthetic graph of 2.4M edges and 3.6M claims fell from seconds to milliseconds, and they
  no longer grow with the number of collections the reader can see. What each reader can see is unchanged.
