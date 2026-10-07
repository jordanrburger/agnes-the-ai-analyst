# 21 — What audit trail must exist, in the source and in Agnes, for a compliance review (e.g. SOX)?

Type: research
Status: resolved
Blocked by: 04

## Question

Which modes put the end user in the source's own audit log, how Agnes' audit (`turn_id`, job labels) links to it, and what a customer's compliance reviewer needs to see.

## Answer

Only delegated credentials put the person in the source's own log: BigQuery `principalEmail`, Snowflake `QUERY_HISTORY.USER_NAME` + `ACCESS_HISTORY` (objects, columns, policies applied), Databricks `system.access.audit` / `query.history.executed_by`, M365 unified audit `UserId` (+ Agnes `AppId`). A shared service identity leaves only Agnes' own log, which the source owner does not control, and the source's access reviews see one principal holding the union of everyone's access — a common SOX ITGC finding, accepted only with compensating controls.

Agnes must record per read, in any mode: Agnes user, mapped source principal, source + object, statement or hash, time, credential mode (delegated/service), the source's job/query id (BQ `jobId`, Snowflake `QUERY_ID`, Databricks `statement_id`) for joins, agent/on-behalf-of context, consent grants/revocations and refresh failures; append-only, retention per customer policy. SOX expectations (general practice): unique ids, no shared accounts on financial data, prompt removal of leavers, periodic access reviews, per-individual attribution.
