# 10 — Which delegated (user-consented) credential flow does each source support for data reads?

Type: research
Status: resolved
Blocked by: —

## Question

Google OAuth (`bigquery.readonly`, reauth/session-control behaviour), Snowflake OAuth / External OAuth (Entra, Okta) with role selection, Databricks OAuth U2M, Microsoft Graph delegated (`Sites.Read.All`, `Files.Read.All`), Keboola. Token lifetimes, refresh-token revocation, admin consent requirements, and whether an offline/scheduled run can hold one.

## Answer

All warehouse/document sources in scope support a delegated read under the user's own credential except **Keboola**.

- **Google / BigQuery.** `jobs.query` + `getQueryResults` accept `cloud-platform.read-only`; `jobs.insert` needs `bigquery` or `cloud-platform`; **`bigquery.readonly` is not accepted by any v2 method** (checked in the discovery document). Agnes does not use incremental consent (`include_granted_scopes`): every flow names each scope it needs, and with the flag Google merges in grants the person gave other clients in the same Google Cloud project; a user reported that this ended the authorize step on a Google 500. Refresh tokens: no fixed lifetime, die after 6 months unused or on revoke, ~100 per user per client. Internal app (customer's own org) needs no verification. **Google Cloud session control (1–24 h) revokes refresh tokens for apps using Cloud scopes unless the admin marks the client Trusted** — offline/scheduled use depends on that exemption.
- **Snowflake OAuth (custom client).** Access 10 min, refresh up to 90 days; role pinned with `session:role:X` or `session:role-any`; `OAUTH_USE_SECONDARY_ROLES` defaults to `NONE` (user may see less than in Snowsight); admin roles blocked. **External OAuth (Entra/Okta)** reuses the IdP token (Entra 90-day rolling refresh), supports secondary roles — best fit when the customer signs into Agnes with Entra. PATs (15 days default, role-restrictable) are a pasted credential, fallback only.
- **Databricks.** OAuth U2M custom app integration, scope `all-apis offline_access` or `sql`; refresh default 7 days, max 90; revoking consent does not kill live refresh tokens (disable the integration/user to stop). Apps-only OBO header does not apply to Agnes.
- **Microsoft Graph.** Delegated `Sites.Read.All` / `Files.Read.All` / `Sites.Selected` (+ per-site grant); plan for admin consent; refresh 90 days rolling; CAE (`cp1`) enforces revocation within minutes.
- **Keboola.** No per-user OAuth or delegated flow. Per-person enforcement only if an admin issues a limited token per person or group, stored in Agnes.
- **Offline/scheduled:** possible via refresh tokens everywhere above; breakers are Google session control without Trusted exemption, Databricks' 7-day default, Snowflake's 90-day ceiling.

## Measured 2026-09-30 (sandbox, persona token with only `cloud-platform.read-only`)

- `client.query()` default (`jobs.insert`) → 403 `ACCESS_TOKEN_SCOPE_INSUFFICIENT`; `jobs.query` (`api_method="QUERY"`, `query_and_wait`) works. Correction from the live sandbox e2e: the Storage Read API (`BigQueryRead.CreateReadSession`) refuses the `cloud-platform.read-only` token with 403 `ACCESS_TOKEN_SCOPE_INSUFFICIENT`, so passthrough downloads results over REST only.
- `jobs.query` dry runs validate permissions but return no `totalBytesProcessed`.
- `maximumBytesBilled` is enforced server-side (400 `bytesBilledLimitExceeded`); `total_bytes_processed` is available after a QUERY-method run.
- Decision: keep the read-only scope; passthrough runs only through `jobs.query` with `maximumBytesBilled`; no pre-execution byte estimate in passthrough.
