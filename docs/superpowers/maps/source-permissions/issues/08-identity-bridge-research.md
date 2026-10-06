# 08 — How is an Agnes user's principal identity and transitive group set obtained in each source?

Type: research
Status: resolved
Blocked by: —

## Question

Per source: the immutable principal id (Google subject/email, Entra `oid`+`tid`, Snowflake user/login name, Databricks user id / SCIM, Keboola), how to resolve transitive groups/roles, what licence or admin consent that needs, and how fresh it can be.

## Answer

Researched 2026-09-30 (vendor docs; [unverified] = still to confirm).

| Source | Immutable principal key | Transitive groups | Needs | Freshness |
|---|---|---|---|---|
| Google | OIDC `sub` (email can change; keep `sub → current email` because BigQuery IAM and audit logs use the **email**) | Cloud Identity `searchTransitiveGroups` / `checkTransitiveMembership`; Admin SDK `groups.list?userKey=` is direct only | Workspace Enterprise / Cloud Identity Premium for transitive search; caller must see every group in the chain (admin SA or DWD) | poll only |
| Entra | `(tid, oid)` — never UPN/email; `sub` is per app | `/users/{oid}/transitiveMemberOf`; token `groups` claim caps at 200 (overage → Graph) | `GroupMember.Read.All` (admin consent) | Graph live; token groups frozen ~60–90 min; CAE does not react to group changes [unverified] |
| Snowflake | user `NAME` (what `QUERY_HISTORY.USER_NAME` shows) vs `LOGIN_NAME` (what auth matches); External OAuth maps a token claim to `LOGIN_NAME` or `EMAIL_ADDRESS` | IdP groups arrive as roles via SCIM; effective set = `SHOW GRANTS TO USER` + role-to-role closure | SCIM integration | SCIM cycle (~40 min on Entra) [unverified for Snowflake] |
| Databricks | account user `id` + `userName` | account groups (nested) via account SCIM or `/Me` | SCIM or Azure automatic identity management | UC evaluates group membership at query time |
| Keboola | none per person — a token (master token per project admin, or admin-created limited tokens) | none | — | — |
| SharePoint | Entra `oid` | Entra groups as above; SharePoint site groups are separate objects (`/_api/web/sitegroups`) | only needed in mirror mode | — |

Store `(system, tenant, immutable id)` plus the current display key the source's own ACLs and logs use (email for BigQuery, `NAME` for Snowflake), and alert when they diverge.
