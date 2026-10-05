# 12 — What may leave the server as a copy (agnes pull, snapshots, materialized parquet, knowledge.duckdb), and what guarantee is stated for it?

Type: grilling
Status: resolved
Blocked by: 04, 05

## Question

Smallest-grain rule: a copy must equal what the source would return to that user at copy time. Decide: per-user extracts only; TTL and re-validation on next pull; which content is never distributed; how the guarantee boundary (no retroactive revocation) is documented and modelled.

## Answer

Decided with the user, 2026-09-30.

1. **Nothing from a protected source is persisted off the server.** For a source with the feature on (passthrough or mirror), no `agnes pull` parquet, no snapshot, no `knowledge.duckdb` chunk, no local result cache. Protected tables are `remote`/`server_only` by construction.
2. **A query result may reach the user's own client** (`agnes query --remote`, MCP, chat): it is that user's own view of the source. It is shown, not stored by Agnes.
3. **Existing local copies are deleted** by the CLI on the next `agnes pull` / `agnes update` after the feature is switched on, and the deletion is recorded. Stated boundary: what is already on a disk cannot be recalled before the CLI runs again.
4. **Accepted limit (user decision):** Claude Code session transcripts uploaded by `agnes push` keep today's behaviour even when they contain protected query results; the guarantee does not cover them. The spec and the TLA+ model must state this limit explicitly (an `EXPECT: violation` config), and it is a candidate to revisit.
