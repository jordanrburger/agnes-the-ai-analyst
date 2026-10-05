# 11 — Where does a read under a user's credential execute so the credential cannot reach another request?

Type: prototype
Status: resolved
Blocked by: 10

## Question

Options: a fresh `:memory:` DuckDB per request (measured isolated), a per-user pool keyed by (user, source, token generation), or the source's own API (BigQuery jobs, Snowflake SQL API, Databricks Statement API, Graph). Measure latency and correctness on the BQ sandbox with two concurrent personas; decide how the shared analytics connection, DuckLake reader, BQ session pool and process-wide token cache are kept credential-free.

## Answer

Spike on the BigQuery sandbox (`zdenek-databricks`), 2026-09-30; throwaway code, not in the repo. Four personas, 40–60 mixed concurrent requests (8 workers), each checked against the rows that persona must get through RLS behind an authorized view. DuckDB 1.5.2 + community `bigquery` extension, `google-cloud-bigquery` 3.41.

| Variant | Wrong results | p50 | p95 |
|---|---|---|---|
| C1 BigQuery jobs API, fresh client with the user's token | 0 / 40 | 1.34 s | 2.36 s |
| C2 BigQuery jobs API, client cached per user | 0 / 40 | 1.17 s | 1.72 s |
| A fresh `:memory:` DuckDB per request, user's token as secret, `bigquery_query()` | 0 / 40 | 2.67 s | 3.48 s |
| B one `:memory:` DuckDB per user, serialized per user | 0 / 40 | 3.84 s | 15.06 s |
| **Control: today's shape — one shared connection, secret swapped per request** | **1 / 60** + deterministic leak | 2.26 s | 3.06 s |

**Leak confirmed on real data.** Deterministic interleave on the shared connection: the analyst's request set its token, an HR request replaced it, the analyst's query then returned **8 rows (HR's view, incl. salaries) instead of 1**. Under concurrency, 1 of 60 requests came back with another persona's rows; concurrent `CREATE OR REPLACE SECRET` also raises write-write conflicts. A leak that fires once in 60 will not be caught by ordinary tests — isolation must be structural (gateway, 16) and modelled (07).

**Decision (for the spec):**
- **Default executor: the source's own API under the user's credential** (BigQuery jobs API; by analogy Snowflake SQL API, Databricks Statement Execution API, Graph) — fastest and isolated by construction. A per-user client cache is fine when keyed by (user, source, token generation).
- **When DuckDB-side processing is needed** (joining with server-side local data, DuckDB SQL dialect): a **fresh `:memory:` DuckDB per request**, closed after the request. Never a pooled connection shared across users.
- **Rejected:** per-user pooled DuckDB (latency tail, and it still needs token-generation keying); any user credential on the shared analytics connection, the DuckLake reader, the BQ session pool or the process-wide token cache.
- Passthrough needs `jobUser` on the billing project — a per-user grant the customer must make. It never uses the Storage Read API (the read-only scope is refused by `CreateReadSession`), so `readSessionUser` is not needed.
