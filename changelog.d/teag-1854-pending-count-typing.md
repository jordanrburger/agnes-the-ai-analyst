### Internal
- Guard the DuckDB memory-domain suggestion pending count against a missing result row and explicitly return an integer, matching Postgres and resolving a type-checking error.
