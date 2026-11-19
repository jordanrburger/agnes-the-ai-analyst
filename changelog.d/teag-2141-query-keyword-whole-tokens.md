### Fixed
- **`agnes query` no longer refuses a read-only SELECT whose column names contain a blocked
  keyword.** Columns such as `workload`, `last_update`, `soft_delete` or `recall`, and quoted
  identifiers such as `"delete me"`, used to be refused as if they were `LOAD`, `UPDATE`,
  `DELETE` or `CALL`. The query guard on `/api/query`, the MCP query tool and the remote query
  engine now matches those keywords as whole SQL tokens, and also catches them when they are
  separated by a tab, newline, comment or non-breaking space instead of a plain space.
