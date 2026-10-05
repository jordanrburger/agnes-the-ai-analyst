# 01 — What is the finest permission grain each source offers, and how is each primitive read and evaluated?

Type: research
Status: resolved
Blocked by: —

## Question

For BigQuery, Snowflake, Databricks Unity Catalog, SharePoint/OneDrive (Microsoft Graph), Keboola and MCP sources, list every access-control primitive down to the smallest grain (object IAM / grants, role hierarchy, row policies, column policies, masking, tag-based policies, projection/aggregation policies, secure/authorized views, document/item ACLs, sharing links, sensitivity labels). For each: which API reads it, whether its evaluation depends on the caller's session identity (`SESSION_USER()`, `CURRENT_ROLE()`, `IS_ACCOUNT_GROUP_MEMBER()` …), and whether it survives a copy out of the source. Output feeds 04, 13 and 14.

## Answer

Researched 2026-09-30 against vendor docs; items marked [unverified] still need a sandbox check.

| Source | Finest grain | Primitives | Caller identity in evaluation | Survives copy out |
|---|---|---|---|---|
| BigQuery | cell (row × column), masked value | project/dataset/table/view IAM, IAM conditions, deny + tag-based IAM, authorized views/datasets/routines, row access policies (`FILTER USING`, `SESSION_USER()`, subqueries), policy tags (Fine-Grained Reader), data policies (predefined masks, custom UDF masks) | yes — principal + groups; `SESSION_USER()` in RLS; masked vs clear by role | no for IAM; copy job/snapshot need `TRUE`-filter + Fine-Grained Reader; extract exports only caller-visible rows; CTAS carries values, not tags/policies [unverified] |
| Snowflake | cell, masked value, query shape | object grants, role hierarchy + database/application roles, secondary roles, secure views/UDFs, row access policies, masking policies (conditional, tag-based), projection policies, aggregation policies (min group size) | yes — `CURRENT_ROLE()`, `IS_ROLE_IN_SESSION()`, `INVOKER_ROLE()`, `INVOKER_SHARE()`; mapping tables read as the policy owner | CTAS writes filtered rows and **masked values** with no policy; CLONE keeps policy references |
| Databricks UC | cell, masked value | privileges on metastore→catalog→schema→object, dynamic views, row filters, column masks (SQL/Python UDFs), ABAC policies on governed tags (GA; DENY in beta) | yes — `current_user()`, `is_account_group_member()`, `TO`/`EXCEPT` principals | clones and open Delta Sharing refused for filtered/masked tables; CTAS materialises what the reader saw [unverified] |
| SharePoint/OneDrive | item | site/list/folder/item permissions, broken inheritance, sharing links (anyone / organization / specific people), Restricted Access Control, Purview sensitivity labels (encrypting labels gate opening via usage rights) | yes — users, Entra/M365/SharePoint groups (not expanded by Graph) | no ACL on download; **encrypted labels survive** download |
| Keboola | bucket | master vs limited tokens, `bucketPermissions` read/write/manage, component access | the token is the identity | no |
| MCP | whatever the server enforces behind opaque OAuth scopes | OAuth 2.1 scopes, step-up on `insufficient_scope`, audience-bound tokens | server-side | n/a |

Read paths: BQ `getIamPolicy`, `rowAccessPolicies.list/getIamPolicy`, schema `policyTags`, Data Policy API; Snowflake `POLICY_REFERENCES()`, `GET_DDL`, `ACCOUNT_USAGE.*_POLICIES`, `GRANTS_TO_ROLES/USERS`; UC `SHOW GRANTS`, `information_schema.row_filters`/`column_masks` (lists only what the caller may see), `SHOW POLICIES`; Graph `/drives/{d}/items/{i}/permissions` (a non-owner sees only entries that apply to itself), `extractSensitivityLabels`; Keboola `/v2/storage/tokens`.
