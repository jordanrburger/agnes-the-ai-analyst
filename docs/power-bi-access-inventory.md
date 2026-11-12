# Power BI access inventory (read-only)

`scripts/pbi_access_inventory.py` lists what a Power BI tenant enforces that
the warehouse does not: RLS roles with their members and DAX filters, which
reports and apps read which dataset, which warehouse tables each dataset
reads, and who can open each app. It is an inventory and enforces nothing
itself. Power BI stays the source of truth for these rules: the client is not
asked to move them into the warehouse or to maintain a new table. The
inventory exists so a consultant can count the distinct filter patterns
(expected: three or four, not one per dashboard) and find the rows each one
keys on, which is the input for replicating them in Agnes with
[table access policies](table-access-policies.md#mapping-tables). The scan
returns each filter's DAX text but not the rows of a bridge table that lives
only inside the model, so reading those rows is a separate step the
inventory does not take.

The instrument runs on the consultant's or the client's machine against the
client's own tenant with a credential the client holds. It needs no Agnes
instance and no Agnes-operator cloud account, so on-prem parity holds by
construction. It is stdlib-only Python, and the only HTTP calls it sends are the
`POST` that exchanges the client secret for a token, `GET` requests, and the
`POST admin/workspaces/getInfo` that starts a metadata scan — the scanner
API's own start verb, which writes nothing to the tenant. Redirects are never
followed, so neither the secret nor the bearer token can reach a host other
than the configured authority and API base.

Contents:

1. [Which API answers which question](#1-which-api-answers-which-question)
2. [Datasets to warehouse tables](#2-datasets-to-warehouse-tables)
3. [App audiences: not exposed](#3-app-audiences-not-exposed)
4. [Tenant-admin runbook](#4-tenant-admin-runbook)
5. [Running the instrument](#5-running-the-instrument)
6. [Reading the output](#6-reading-the-output)
7. [Shipping form](#7-shipping-form)

## 1. Which API answers which question

### RLS roles, DAX filters and members: the Admin Scanner API

The scanner API (four admin endpoints, collectively "metadata scanning") is
the one REST route that returns, per dataset, the RLS **roles**, each role's
**members** and each role's **table filter expressions**. Verified against the
current reference on 2026-10-12:

| Call | Limit | Returns |
|---|---|---|
| [`POST admin/workspaces/getInfo`](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-post-workspace-info) with `datasetSchema=true&datasetExpressions=true&datasourceDetails=true&lineage=true&getArtifactUsers=true`, body `{"workspaces": [...]}` | 1–100 workspace ids per call, 500 calls/hour, 16 simultaneous | `{"id": <scanId>, "status": "NotStarted"}` |
| [`GET admin/workspaces/scanStatus/{scanId}`](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-status) | 10 000/hour (poll every 30–60 s) | `status`: `NotStarted` / `Running` / `Succeeded` / `Failed` |
| [`GET admin/workspaces/scanResult/{scanId}`](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-result) | 500/hour; a result stays readable for 24 hours | the payload below |
| [`GET admin/workspaces/modified`](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-modified-workspaces) (`excludePersonalWorkspaces`, `excludeInActiveWorkspaces`) | 30/hour | every workspace id in the tenant, for `--workspaces all` |

In the scan result (`WorkspaceInfoResponse`), each `workspaces[].datasets[]`
(`WorkspaceInfoDataset`) carries:

- `roles[]` (`Role`): `name`, `modelPermission` (`Read`), `members[]`
  (`RoleMember`: `memberName`, `memberId`, `memberType` = `User` / `Group`,
  `identityProvider` = `AzureAD`) and `tablePermissions[]`
  (`RoleTablePermission`: `name` = the table, `filterExpression` = the DAX).
- `tables[]` (`Table`): `name`, `columns[]`, `measures[]`, and `source[]`
  (`ASMashupExpression.expression` = the Power Query / M text that loads the
  table), plus `expressions[]` (`Expression`: the dataset's shared M queries
  and parameters by `name`).
- `datasourceUsages[].datasourceInstanceId`, resolved against the top-level
  `datasourceInstances[]` (`Datasource`: `datasourceType`,
  `connectionDetails.{server,database,url,path,kind}`, `datasourceId`,
  `gatewayId`).
- `users[]` (`DatasetUser`, with `getArtifactUsers=true`), and the same on
  `reports[]` (`reportUserAccessRight`) and on the workspace
  (`groupUserAccessRight`).
- `schemaRetrievalError`: set, with the reason, when the subartifact metadata
  (tables, expressions, and therefore filters) could not be returned.

`workspaces[].reports[]` (`WorkspaceInfoReport`) carries `datasetId`,
`datasetWorkspaceId` (when the dataset lives elsewhere) and `appId`, returned
only when the report is published in an app — this is how a dataset is linked
to the apps that expose it.

**Permission and tenant settings.** The caller is a Fabric administrator
(delegated token, scope `Tenant.Read.All`) or a service principal. For the
service principal (the instrument's path) Microsoft's
[enable service principal authentication for admin APIs](https://learn.microsoft.com/en-us/fabric/admin/enable-service-principal-admin-apis)
and [set up metadata scanning](https://learn.microsoft.com/en-us/fabric/admin/metadata-scanning-setup)
require, all under **Tenant settings → Admin API settings** in the Fabric
admin portal:

| Setting | Unlocks | Scoped to |
|---|---|---|
| **Service principals can access read-only admin APIs** (older portals label it "Allow service principals to use read-only admin APIs") | every call in the table above | a security group the service principal is a member of — the setting is applied to *specific security groups*, so the app registration must be in that group |
| **Enhance admin APIs responses with detailed metadata** | `datasetSchema=true`: tables, columns, measures | tenant-wide (optionally a group) |
| **Enhance admin APIs responses with DAX and mashup expressions** | `datasetExpressions=true`: measure DAX, **table M expressions and RLS `filterExpression`** — only enables after the detailed-metadata setting | tenant-wide (optionally a group) |

Two facts that trip setups up: the Entra app registration must carry **no
admin-consent-required Power BI API permissions** at all (the admin APIs refuse
a service principal that has any; delegated and service-principal paths are
mutually exclusive), and a dataset returns its subartifact metadata only once
it has been refreshed or republished *after* the settings were enabled —
until then the scan returns the dataset with `schemaRetrievalError` or without
`tables`, which the instrument reports under *datasets without schema*. Per
Microsoft's [run metadata scanning](https://learn.microsoft.com/en-us/fabric/governance/metadata-scanning-run),
datasets with object-level security, real-time datasets, live connections to
Analysis Services, Excel datasets and datasets over 1 GB in shared capacity
also return no subartifact metadata. Metadata scanning needs no licence and
covers non-Premium workspaces.

### Alternatives considered

- **XMLA endpoint / Tabular Object Model.** Connecting to
  `powerbi://api.powerbi.com/v1.0/myorg/<workspace>` with the Analysis
  Services client libraries exposes `Model.Roles` with `Members` and
  `TablePermissions[].FilterExpression`
  ([XMLA endpoint](https://learn.microsoft.com/en-us/fabric/enterprise/powerbi/service-premium-connect-tools),
  [TOM](https://learn.microsoft.com/en-us/analysis-services/tom/introduction-to-the-tabular-object-model-tom-in-analysis-services-amo)).
  It is complete and authoritative but needs a Premium, Premium-per-user or
  Fabric capacity for every workspace, the tenant setting *Allow XMLA
  endpoints and Analyze in Excel with on-premises semantic models*, a
  per-workspace **Contributor or higher** role (Build-only callers are
  "database readers" and cannot read model metadata), the .NET client
  libraries (no stdlib Python path), and one connection per workspace. The
  scanner API answers the same question for the whole tenant from one
  service principal with no capacity requirement, so TOM is the fallback for
  a dataset the scan reports as unsupported, not the primary route.
- **Non-admin `GET groups/{id}/datasets`**
  ([reference](https://learn.microsoft.com/en-us/rest/api/power-bi/datasets/get-datasets-in-group)).
  Needs only workspace membership, but its `Dataset` object has **no roles,
  members or filters** — only the flag `isEffectiveIdentityRolesRequired`
  ("RLS is defined inside the .pbix"). Useful as a yes/no probe, nothing more.
- **`GET admin/groups?$expand=datasets,reports,users`**
  ([reference](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/groups-get-groups-as-admin),
  50/hour). Lists workspaces and their items with users, again without roles.
  The scan result already contains everything it returns.
- **The RLS Security page** in the service
  ([row-level security](https://learn.microsoft.com/en-us/fabric/security/service-admin-row-level-security))
  shows role members per dataset to a workspace Contributor or higher, one
  dataset at a time, with no export.

## 2. Datasets to warehouse tables

The scan result gives two views of a dataset's sources, and the instrument
reports both:

- `datasourceInstances` — the connection level (`datasourceType` such as
  `Sql`, `Snowflake` via `Extension`, `connectionDetails.server` /
  `database` / `path`). Reliable, but it names the database, not the table.
- `tables[].source[].expression` — the M query that loads each model table.
  The instrument recovers table names from it, **best effort**, by reading:
  the connector call (`Sql.Database("server", "db")`,
  `Snowflake.Databases("account", "warehouse")`, `Databricks.Catalogs(...)`,
  `GoogleBigQuery.Database(...)`, `PostgreSQL.Database(...)`, any
  `<Vendor>.Database|Databases|Catalogs|Contents|DataSource|Workspace|Lakehouse|Warehouse|Tables`)
  and its first two arguments; the navigation steps
  (`Source{[Schema="s", Item="t"]}[Data]` or the
  `{[Name="x", Kind="Database"|"Schema"|"Table"|"View"]}` chain); a
  `Value.NativeQuery(Source, "SELECT …")` whose `FROM` / `JOIN` references are
  listed; and a step that references one of the dataset's shared
  `expressions[]` (a `let Source = WarehouseSql, …` pattern), which is
  resolved up to three levels deep.
  A connector argument or a navigation `Name` may be a Power Query parameter
  instead of a literal (`Name = DatabaseName`); the instrument reads the
  parameter's current value from the dataset's shared `expressions[]`
  (`"value" meta [IsParameterQuery=true, …]`). M escapes in strings
  (`#(lf)`, `#(tab)`, `#(cr,lf)`, `#(000D)`) are decoded before a native query
  is read, and `/* … */` and `// …` comments are skipped, so commented-out
  steps do not count as sources. For `Snowflake.Databases` the second argument
  is the warehouse, reported as `warehouse`; `database` comes from the
  navigation step (`Kind="Database"`, or the first `{[Name=…]}` step when it
  has no `Kind`).

A model table that navigates to several warehouse tables, or combines a
navigated table with a `Value.NativeQuery`, lists every one of them in
`source_tables`. Connector arguments are copied with any `password=`,
`pwd=`, `token=`, `key=`-style pair and any URL query string replaced by
`<redacted>`, in both redaction modes, since a connection secret belongs in
no inventory. A table whose M text builds data in memory (`List.Dates`, `#table`,
`Table.FromRows`), reads a file, or navigates with a step the parser does not
know is reported with `source_tables: []` and its raw `sources` kept in the
JSON for a person to read. Each model table carries `source_status`:
`resolved` (at least one warehouse table named), `connector_without_table`
(a connector call was found but no table, such as a CSV file read with
`File.Contents`), `no_connector` (no connector call the parser knows: a DAX
calculated table, data entered in Power BI, a table built in M, or a custom
connector function) and `no_expression` (the scan returned no source
expression). `summary.unresolved_tables` counts `connector_without_table`;
`summary.tables_by_source_status` counts all four.

The M and DAX text is read by single-pass tokenizers (possessive quantifiers,
no backtracking regex over the whole expression), so a hostile expression from
the tenant cannot stall the run; `tests/test_pbi_access_inventory.py` feeds it
twenty-thousand-character pathological inputs.

## 3. App audiences: not exposed

**No Power BI or Fabric REST endpoint lists a workspace app's audiences or the
groups assigned to each.** Checked on 2026-10-12:

- [`GET admin/apps?$top=N`](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/apps-get-apps-as-admin)
  (200/hour) returns `AdminApp`: `id`, `name`, `description`, `publishedBy`,
  `lastUpdate`, `workspaceId`. No audiences.
- [`GET admin/apps/{appId}/users`](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/apps-get-app-users-as-admin)
  (200/hour) returns `AppUser`: `identifier`, `emailAddress`, `displayName`,
  `graphId`, `principalType` (`User` / `Group` / `App` / `None` for "entire
  organization"), `appUserAccessRight`. It is the **flattened union of every
  audience** — a user in one audience and a user in all of them look the
  same. Microsoft's community moderators state the API "doesn't support
  returning information about the Audiences"
  ([Issues thread, status *Investigating*](https://community.fabric.microsoft.com/t5/Issues/GetAppUsersAsAdmin-API-Audience-Support/idi-p/2833610),
  [Ideas request, status *Needs votes*](https://community.fabric.microsoft.com/t5/Fabric-Ideas/Power-BI-REST-API-give-you-the-list-of-users-in-the-Audiences/idi-p/4512644)).
- The scanner result has no `apps` object; `reports[].appId` and
  `dashboards[].appId` say *which* app an item is published in, not which
  audience sees it.
- The non-admin [`GET apps`](https://learn.microsoft.com/en-us/rest/api/power-bi/apps/get-apps)
  returns the same `App` shape, is the caller's installed apps only, and does
  not support service principals.
- The Fabric REST API's admin surface (items, workspaces, tenant settings,
  labels) has no apps or audiences resource; *org apps*, the Fabric item that
  succeeds workspace apps, are a different object and not what the clients
  in question use.
- The admin portal has no audience export; the only place the mapping is
  visible is the app's **Audience** tab (*Manage audience access*) in the
  service, one app at a time
  ([publish a workspace app](https://learn.microsoft.com/en-us/power-bi/collaborate-share/service-create-distribute-apps#create-and-manage-multiple-audiences)).

The instrument therefore writes `"app_audiences": "not_exposed_by_api"` on every
app and carries the closest substitute: the app's users with their
`access_right` and `principal_type`, the per-report users from the scan
(`reports[].users[]`, the same data as
[`GET admin/reports/{id}/users`](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/reports-get-report-users-as-admin)),
and the group object ids (`graph_id` / `member_id`) so the consultant can
resolve membership in Entra. The consultant reads the audience → group mapping
off the app's Audience tab (a screenshot per app, up to 25 audiences each)
and matches it to the groups the inventory names. Where an audience maps to
one Entra group, that group's membership — not the audience — is what a
replicated rule ends up keying on, so the inventory still names the right
object.

## 4. Tenant-admin runbook

The client's **Fabric (Power BI) tenant administrator** does this once. It
takes about fifteen minutes and creates a credential the client keeps.
Placeholders in angle brackets.

1. **Register an application in Microsoft Entra ID.** Entra admin center →
   *App registrations* → *New registration*; name it
   `<org>-pbi-access-inventory`, single tenant, no redirect URI. Note the
   **Application (client) ID** and the **Directory (tenant) ID**.
2. **Add no Power BI API permissions.** Under *API permissions* leave the
   default `User.Read` (Microsoft Graph, delegated) or remove it; add
   **nothing** under *Power BI Service*. The read-only admin APIs refuse a
   service principal that has any admin-consent-required Power BI permission
   ([Microsoft's check](https://learn.microsoft.com/en-us/fabric/admin/enable-service-principal-admin-apis#how-to-check-if-your-app-has-admin-consent-required-permissions)).
3. **Create a client secret** (or upload a certificate): *Certificates &
   secrets* → *New client secret*, expiry 90 days or the client's policy.
   Copy the value once; it is never shown again. Hand it to the operator
   over the client's secret channel, never by email or chat.
4. **Create a security group** in Entra (*Groups* → *New group*, type
   **Security**), e.g. `<org>-pbi-admin-api-readers`, and add the app
   registration's **service principal** as a member (search by the app's
   name; the entry is the enterprise application, not a user).
5. **Enable the three tenant settings.** Fabric portal → *Settings* → *Admin
   portal* → *Tenant settings* → **Admin API settings**:
   - *Service principals can access read-only admin APIs* → **Enabled**,
     *Specific security groups* → the group from step 4.
   - *Enhance admin APIs responses with detailed metadata* → **Enabled**.
   - *Enhance admin APIs responses with DAX and mashup expressions* →
     **Enabled** (available only after the previous one).
   Tenant settings take up to fifteen minutes to propagate.
6. **Refresh or republish the datasets of interest** once after step 5. A
   dataset returns its tables, expressions and RLS filters only after a
   refresh or republish that happened with the settings on; the instrument
   lists datasets still missing schema metadata so the admin can refresh
   those and the operator can run again.
7. **Optional, for the XMLA fallback only:** add the service principal as
   *Contributor* to any workspace whose dataset the scan reports as
   unsupported (object-level security, live connection, over 1 GB in shared
   capacity), and confirm *Allow XMLA endpoints and Analyze in Excel with
   on-premises semantic models* is enabled. Not needed for the inventory
   itself.
8. **Give the operator** the tenant ID, the client ID and the secret, and the
   list of workspace IDs to scan (workspace *Settings* → *About*, or
   `--workspaces all`). Revoke the secret when the engagement ends.

Nothing in this runbook grants write access: the read-only admin APIs cannot
change a workspace, a dataset, a role or a setting.

## 5. Running the instrument

```bash
export PBI_TENANT_ID=<tenant-id> PBI_CLIENT_ID=<client-id>
read -s PBI_CLIENT_SECRET && export PBI_CLIENT_SECRET
scripts/pbi_access_inventory.py --workspaces all --json inventory.json
```

- Credentials come from `PBI_TENANT_ID`, `PBI_CLIENT_ID`, `PBI_CLIENT_SECRET`
  or from a hidden prompt when a terminal is attached. They are never
  accepted on argv or in a URL. The token is acquired with the client
  credentials grant against
  `https://login.microsoftonline.com/<tenant>/oauth2/v2.0/token` for scope
  `https://analysis.windows.net/powerbi/api/.default`
  ([client credentials flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-client-creds-grant-flow)).
- `--workspaces all` lists every active non-personal workspace
  (`--include-personal` adds personal ones); `--workspaces <id>,<id>` scans
  a subset. Scans run in batches of 100 (`--batch-size`), sequentially,
  polled every 20 s (`--poll-interval`); a tenant that would need more than
  450 scan calls is refused with a request to split the run across hours.
- `--redact` (default) replaces every user email, display name and group
  name with `h:<hmac prefix>` keyed by a random per-run key that is kept
  nowhere, and strips email literals out of DAX filters; object ids
  (`graph_id`, a member's `id`) and all structural names (workspaces,
  datasets, tables, roles) stay. The result is pseudonymous within one run
  — the same group gets the same `h:` value across roles and apps, so it
  can be correlated — and unlinkable across runs; it is not a substitute for
  keeping the bundle with the client. `--no-redact` keeps principals in
  clear text, for a bundle that stays with the client.
- `--raw-out raw.json` saves the unredacted API payloads next to the report;
  `--from-raw raw.json` rebuilds the inventory from them with no network
  call. Run once with `--no-redact --raw-out` on the client's side, hand the
  raw file nowhere, and derive redacted reports from it as often as needed.
- App users are listed for up to 150 apps per run (`--app-users-limit`, the
  API allows 200 calls/hour), apps published from the requested workspaces
  first; apps beyond the limit carry `users_status: skipped_rate_limit`, and
  an app whose user list came back malformed carries `invalid_response`. `--skip-apps` skips the two app calls.
- Sovereign clouds: `--authority` and `--api-base` (both must be `https://`).

Exit codes: `0` the inventory ran, `2` it could not (missing credentials, a
refused token — usually step 2 or 5 of the runbook — a failed scan, or a
scan batch still running after `--scan-timeout`, default 30 minutes).

The instrument never runs on an Agnes instance and reaches no Agnes
endpoint: the Microsoft hosts it talks to (`login.microsoftonline.com`,
`api.powerbi.com`) are the client's own identity and BI tenant, reached from
the operator's machine, so they are not an instance egress and have no row
in the on-prem egress inventory. The `PBI_*` variables are how the
operator's shell hands the credential to a one-shot process; they are not
instance configuration and never reach `instance.yaml` or the vault.

## 6. Reading the output

The text report leads with the two numbers the consultant needs:

```
FILTER PATTERNS: 4 distinct (table/column names kept), 3 shapes (names abstracted), 2 dynamic, over 6 filter expressions
   1. x3   static  [Region] = <s>
      used by: Ledger/Entity, Sales Model/East, Sales Model/West
   2. x1   dynamic [UserEmail] = USERPRINCIPALNAME()
      used by: Sales Model/Region Dynamic
```

- A **pattern** is a DAX filter with whitespace and identifier casing folded
  (one space between tokens, so `[Region]="West"` and `[Region] = "West"` are
  the same), string and number literals replaced by `<s>` / `<n>`, literal
  lists folded to `{<s>, ...}`, and table and column names kept. `[Region] = "West"` and
  `[Region] = "East"` are one pattern: one replicated rule (`user → region`)
  serves both roles.
- A **shape** also abstracts the names (`[<c>] = <s>`). The shape count is
  the lower bound on rule *kinds*; the pattern count is the number of rules
  to replicate. Both are in `summary` in the JSON, and each
  pattern lists its `uses` (workspace, dataset, role, table).
- **dynamic** marks `USERPRINCIPALNAME()` / `USERNAME()` / `CUSTOMDATA()` /
  `USEROBJECTID()` filters — the rule already keys on the caller, usually
  over a bridge table in the model whose source the `tables[]` section names.
  A bridge table with no warehouse source holds rows that exist only inside
  the model, which the scan does not return.
- `workspaces[].datasets[]` carries, per dataset, `reports`, `apps`,
  `datasources`, `tables[].source_tables`, `roles[].members`,
  `roles[].table_filters[].pattern_id` and `users`; `apps[]` carries
  `users`, `users_status` and `app_audiences: not_exposed_by_api`;
  `summary.datasets_without_schema` lists the datasets the scan could not
  describe, by reason.

The inventory is only as complete as the scan: a dataset not refreshed since
the tenant settings were enabled shows roles but no filters, and a model
table whose M expression the parser does not understand is listed with its
`source_status`. Both are visible in the report rather than silently absent.

## 7. Shipping form

The spike asked whether this lives as a `scripts/` instrument, an
`agnes admin` CLI command or a marketplace skill. It ships as a
**`scripts/` instrument**, the same shape as [`leak_matrix.py`](leak-matrix.md)
and `scan_ocr_backlog_report.py`:

- It talks to the client's Power BI tenant, not to an Agnes instance. There
  is no Agnes state to read or write and no endpoint to add, so an
  `agnes admin` command would bind a one-off consulting instrument to the
  CLI's release cadence, its dependency set and its instance configuration
  for no gain, and would put a client-tenant credential into a tool whose
  other verbs authenticate to Agnes.
- A marketplace skill is prose: it can tell an agent *how* to run the
  inventory but cannot carry tested code, a recorded fixture or the
  rate-limit and read-only guarantees. A skill that wraps this script is a
  reasonable later addition once the replication workflow stabilises.
- A script in the checkout is what a consultant runs from a laptop with
  `python3` and nothing else, is reviewed and tested like any other code
  here, and is excluded from nothing: it ships in the repository, not in the
  image, and names no customer.

Tests (`tests/test_pbi_access_inventory.py`) cover the two pieces of
non-obvious logic — the DAX normaliser and grouping, the M-expression table
recovery — and one replay of a recorded scan result built from the documented
schema (`tests/fixtures/pbi_scan_raw.json`). Nothing in the tests touches the
network.
