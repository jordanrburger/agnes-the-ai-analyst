# 18 — How do per-user execution, billing and quotas behave per source?

Type: research
Status: resolved
Blocked by: 10

## Question

BigQuery billing project and per-user job quotas, Snowflake warehouse/role credit attribution, Databricks warehouse per user, Graph throttling; effect on caching (per-user result caches).

## Answer

- **BigQuery:** the job runs and bills in the project passed to `jobs.query`; each user needs `bigquery.jobs.create` there. Most quotas are per project; ~300 concurrent API requests per user; an admin-set "query usage per day per user" custom quota exists. Result cache is per user per project; tables with RLS are not cached; revoked access can still hit cached results for up to 24 h.
- **Snowflake:** the OAuth role needs `USAGE` on a warehouse; per-query credits with `user_name` + `query_tag` in `QUERY_ATTRIBUTION_HISTORY`; no per-user credit cap (resource monitors are per warehouse) [unverified].
- **Databricks:** users need `CAN USE` on the warehouse; billing is per warehouse, per-user cost only by pro-rating `system.query.history`.
- **Graph:** throttling per user, per app per tenant and per tenant; delegated calls count against both.
- **Consequence:** Agnes caches become per user (no shared result cache for protected data); cost dashboards attribute via source query tags/labels.
