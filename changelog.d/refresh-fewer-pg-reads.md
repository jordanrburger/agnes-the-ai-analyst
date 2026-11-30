### Changed
- **A per-reader report whose verified numbers fetch from an MCP connection opens faster.** Each
  page of an input is still checked against the reader's current access, but one check no longer
  reads the same account, group, tool and connection rows several times, and resolving the tables
  of one query reads the table list once instead of once per table.
