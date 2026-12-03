### Added
- **One SELECT can join a built-in `agnes_*` table with a registered table on a Postgres-backed instance.** A query
  such as `agnes_sessions_everyone` joined with a usage table by email used to be refused as a v1 limitation. It now
  runs when the registered table is stored on the server, has no access policy and the caller may read it; a
  policied table is still refused with a message that says so, and a table over the 1,000,000-row limit is refused.
  The built-in side keeps its row scope (your own rows, other people's private sessions left out), and the query runs
  on a connection that cannot read files or attach databases. On a DuckDB-backed instance the join is still refused.
  The `username` note on the session tables now says the Claude Enterprise tables join in one SELECT there.
