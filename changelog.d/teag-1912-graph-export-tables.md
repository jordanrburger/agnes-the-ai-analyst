### Added
- **The ops export reports how big the knowledge graph is and whether searches find anything.**
  Two new tables, `graph_size` (one row a day: node, edge and claim totals, documents with
  claims, and whether the graph is on) and `graph_reads_daily` (calls, empty searches, result
  count median and 95th percentile and distinct people as a count, per day), join the export.
  Counts only: no type names, query text, filters or person ids leave the instance. The fleet
  schema must carry both tables before an instance exports them.
