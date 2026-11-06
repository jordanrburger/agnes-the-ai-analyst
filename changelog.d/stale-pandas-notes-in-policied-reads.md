### Internal
- The table sample (`GET /api/v2/sample/{table_id}`) and `POST /api/mcp/query-table/{table_id}` no longer carry notes and a numpy conversion branch left over from their pandas read path; responses are unchanged and a masking policy that emits a duplicate column name still fails closed with `policy_error`.
