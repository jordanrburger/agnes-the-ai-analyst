# 14 — Which source permissions can be mirrored and evaluated faithfully in Agnes, and which force passthrough?

Type: research
Status: resolved
Blocked by: 01

## Question

E.g. BigQuery RLS filters are arbitrary GoogleSQL with `SESSION_USER()` and subqueries; Snowflake row access/masking policies are SQL bodies with `CURRENT_ROLE()`/`IS_ROLE_IN_SESSION()`; UC row filters/column masks are SQL UDFs; SharePoint item ACLs with sharing links. Classify each as mirrorable exactly / approximately (and in which direction) / not at all.

## Answer

Classification (EXACT = Agnes can reproduce the decision for any user; APPROX with direction of error; NO = passthrough only):

- **EXACT:** object-grain grants in all four warehouses/SharePoint given transitive group expansion (BQ IAM without conditions, authorized views, UC privileges, SharePoint item/folder/site permissions incl. broken inheritance and "specific people" links); BQ RLS with plain grantees and constant filters; BQ policy tags as allow/deny of a column; Keboola bucket permissions (per token, not per person).
- **APPROX:** BQ IAM conditions/deny/tag-based conditions (ignore conditional grants → under-share); BQ RLS with `SESSION_USER()` + lookup subqueries (only if the predicate is translated and lookup tables mirrored at the same freshness); BQ predefined masks (hash values will not match BigQuery's); Snowflake grants + role hierarchy (depends on which roles are active — under-share by mirroring the default role only); SharePoint "organization"/"anyone" links (cannot know who holds the link — ignore them → under-share); UC DENY (missing one over-shares).
- **NO (passthrough only):** Snowflake row access / masking / projection / aggregation policies and tag-based masking; UC row filters, column masks, ABAC and dynamic views (arbitrary SQL/Python UDFs over session context); BQ custom-UDF masks; Purview encrypting labels; MCP servers.

**The service identity is itself filtered.** BQ extracts/Storage Read return only the rows the service identity may see unless it is a `TRUE`-filter grantee; Snowflake CTAS writes filtered rows and masked values; UC reads are filtered and even `information_schema.row_filters` is partial. A mirror copy is silently incomplete unless the identity is exempted — and exempting it makes Agnes hold more than any user and re-implement the policy (→ NO). Any mirror must verify completeness (e.g. unfiltered count vs extracted count, or proof of exemption).

**Consequence for the destination:** at the smallest grain, **row and column rules are passthrough-only** on Snowflake and Unity Catalog, and passthrough is the default on BigQuery too; mirror mode is for object grain everywhere and for item grain in SharePoint. A table that carries any row/column policy must be `remote`/`server_only` under the user's credential and never copied.
