# 09 — What single data model maps an Agnes user to principals in every source?

Type: grilling
Status: resolved
Blocked by: 08

## Question

Generalise `user_external_identities` (today: one Entra identity per user, PK on `user_id`) into user → (source system, tenant, principal id, verified_at) with an immutable-id join, never email. Decide ownership of group expansion and freshness.

## Answer

Decided with the user, 2026-09-30 (facts in 08).

1. **Identity comes from the source's own token, never from e-mail matching.** In passthrough the user's OAuth sign-in to the source fixes their principal (Google `sub`, Entra `(tid, oid)`, Snowflake `NAME`, Databricks account user id). In mirror mode, where the user gives no source token, the immutable id from the Agnes sign-in (`sub` / `oid`) is used. One model for all sources: user → (system, tenant, immutable id, display key the source's ACLs and logs use — e.g. e-mail for BigQuery, `NAME` for Snowflake — verified_at). Generalises `user_external_identities` (today one Entra identity per user). Replaces the SharePoint mirror's e-mail join.
2. **Groups for mirror decisions are read from the directory, always transitively** (Entra `transitiveMemberOf`, Google Cloud Identity transitive search), with no prefix filter and periodic refresh. This is separate from today's login group sync, which keeps feeding Agnes RBAC.
3. **Keboola:** an admin creates limited Storage tokens (bucket permissions) in Keboola and assigns them in Agnes to groups or people; Agnes reads under the token that belongs to the user. Finest grain = bucket.
