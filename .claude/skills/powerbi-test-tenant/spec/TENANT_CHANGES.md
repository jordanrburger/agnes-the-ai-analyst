# Power BI test environment: tenant changes (TEAG-411)

Snapshot of `PBI_HOME/TENANT_CHANGES.md` taken 2026-11-13. The live log stays in `PBI_HOME` on the operator's machine; refresh this copy after each change so the teardown does not depend on one machine. Secrets are only referenced by their file name under `PBI_HOME/secrets/`.

Tenant agnesdocumentingestion.onmicrosoft.com (a1c68dba-2c2c-4ecb-a279-2f516c762586).
Every change is also one row tagged TEAG-411 in
`../sharepoint-delta-perms/TENANT_CHANGES.md` (shared tenant log). All objects are
prefixed `pbi-`. Secrets live in `secrets/` (0600) and are passed by path.

| When (UTC) | What | Why | How to undo |
|---|---|---|---|
| 2026-10-22 07:20 | Power BI Pro trial subscription c3705a24-ce7a-40d0-cba4-1c9dde9ca641 (25 licences, free until 2026-11-21; order placed by Tomáš). Post-trial plan set to 1 licence / 1 month / monthly, then recurring billing set to "Cancel on expiration" (admin center shows "Expires on November 22, 2026") | Power BI Pro for the TEAG-411 personas | admin center → Billing → Your products → Power BI Pro → Cancel subscription |
| 2026-10-22 07:24-07:27 | Users pbi-owner, pbi-viewer-acme, pbi-viewer-globex, pbi-viewer-initech, pbi-viewer-norole, pbi-contributor @agnesdocumentingestion.onmicrosoft.com (usage location CZ, no admin roles, Power BI Pro licence each; ids + passwords in secrets/personas.env). Script: scripts/create-personas.sh | personas | `m365 entra user remove --userName <upn> --force` (frees the licence), then purge from deleted users |
| 2026-10-22 07:27 | App registration pbi-admin-reader (appId bc49256a-a1f3-4b0d-b1ad-09de6b2a2992, object 6aad16c0-27b9-451a-934c-bb892323ee07), NO API permissions, client secret 'Default' (expires 2027-10-22) in secrets/pbi-admin-reader.json; service principal 52d0754c-968e-4d0f-90c4-073c037e72af | service principal for Power BI admin/Fabric API tests | `m365 entra app remove --appId bc49256a-a1f3-4b0d-b1ad-09de6b2a2992 --force`; rm secrets/pbi-admin-reader.json |
| 2026-10-22 07:28 | Security group pbi-sp-admin-api (129b5397-8403-45c2-89ea-f55acdb3379e), member: SP of pbi-admin-reader | target group for the Power BI tenant settings | `m365 entra group remove --id 129b5397-8403-45c2-89ea-f55acdb3379e --force` |
| 2026-10-22 07:30 | Power BI Pro (trial) licence added to admin TomasFejfar@ (Tomáš's choice; needed for the Power BI admin portal; E3 untouched) | admin portal access | `m365 entra user license remove --userName TomasFejfar@agnesdocumentingestion.onmicrosoft.com --ids f8a1db68-be16-40ed-86d5-cb42ce701560 --force` |
| 2026-10-22 07:31-07:34 | Power BI tenant settings (admin portal → Tenant settings), each set to Enabled + Specific security groups = pbi-sp-admin-api: "Service principals can access read-only admin APIs" (before: Disabled for the entire organization); "Enhance admin APIs responses with detailed metadata" (before: Disabled); "Enhance admin APIs responses with DAX and mashup expressions" (before: Disabled); "Service principals can call Fabric public APIs" (before: **Enabled for the entire organization**, now narrowed to the group). Verified after reload | SP admin API / scanner tests; Fabric API setting to be toggled on/off by the tests | first three: switch to Disabled; Fabric public APIs: Enabled → The entire organization |
| 2026-10-22 07:35-07:37 | Power BI workspace pbi-sales-prod (0196d19f-6124-427f-9650-989331703915, shared capacity, created by pbi-owner = Admin) with users: TomasFejfar Admin, pbi-viewer-acme/globex/initech/norole Viewer, pbi-contributor Contributor. Semantic model pbi-sales (c840d21d-5bd9-4392-9da8-8cccaa5d753b, Import, created from model/model.bim through the Fabric API, refreshed). Script: scripts/setup_workspace.py | the PROD-like workspace and RLS model | delete the workspace (Power BI → workspace settings → Remove this workspace, or `DELETE https://api.powerbi.com/v1.0/myorg/groups/0196d19f-6124-427f-9650-989331703915` as pbi-owner) |
| 2026-10-22 07:44 | RLS role members set in the service (dataset → Security): Customer Acme = pbi-viewer-acme, Customer Globex = pbi-viewer-globex, Customer Initech = pbi-viewer-initech (members in model.bim are NOT applied by the Fabric API). Script: scripts/rls_members.cdp.py | role membership | removed with the workspace |
| 2026-10-22 08:25 | Report pbi-sales-report (01bfb1a0-a026-49f9-aa5b-c1e0f8037d60) in pbi-sales-prod: three table visuals Sales / OrderLines / Products. Script: scripts/create_report.py | lets a Viewer (no Build permission) see the rows; per-persona check | removed with the workspace |
| 2026-10-22 08:39 | SP pbi-admin-reader (52d0754c-968e-4d0f-90c4-073c037e72af) added to workspace pbi-sales-prod as Viewer (API, POST /groups/{ws}/users as pbi-owner); will be changed to Contributor/Admin during tests and removed at the end | Q-A/Q-D role matrix | DELETE https://api.powerbi.com/v1.0/myorg/groups/0196d19f-6124-427f-9650-989331703915/users/52d0754c-968e-4d0f-90c4-073c037e72af as pbi-owner |
| 2026-10-22 08:40 | Dataset pbi-sales: group pbi-sp-admin-api (129b5397-…, contains only the SP) granted dataset permission ReadExplore (= Build) via API; the API refuses principalType App, so the group is the way to give the SP Build | Q-A Viewer+Build case | DELETE https://api.powerbi.com/v1.0/myorg/groups/0196d19f-6124-427f-9650-989331703915/datasets/c840d21d-5bd9-4392-9da8-8cccaa5d753b/users/129b5397-8403-45c2-89ea-f55acdb3379e as pbi-owner |
| 2026-10-22 08:41 | SP pbi-admin-reader workspace role Viewer → Contributor | Q-A/B/D | see the Viewer row; final undo = DELETE the SP from the workspace |
| 2026-10-22 08:44 | SP pbi-admin-reader workspace role Contributor → Admin | Q-D impersonation as Admin | see Viewer row; final undo = DELETE the SP from the workspace |
| 2026-10-22 08:45 | SP pbi-admin-reader workspace role Admin → Contributor | Q-A Fabric setting off test | final undo = DELETE the SP from the workspace |
| 2026-10-22 08:46 | Tenant setting 'Service principals can call Fabric public APIs': Enabled/Specific security groups=pbi-sp-admin-api → Disabled (applied 08:46 UTC) | Q-A Contributor with the setting off | re-enable: Enabled, Specific security groups = pbi-sp-admin-api, Apply (scripts/pbi_setting.cdp.py) |
| 2026-10-22 09:00 | Tenant setting 'Service principals can call Fabric public APIs' Disabled → Enabled, Specific security groups = pbi-sp-admin-api (restored 08:57 UTC; verified chips + getDefinition 200 at 08:58) | end of Q-A off test | n/a (this is the restore) |
| 2026-10-22 09:02 | RLS role 'Customer Acme' on pbi-sales: member pbi-viewer-globex ADDED in the service (Security page) | Q-C member add freshness | remove pbi-viewer-globex from Customer Acme (Security page), or rls_members flow; verify scan shows 1 member |
| 2026-10-22 09:12 | RLS role 'Customer Acme' on pbi-sales: member pbi-viewer-globex REMOVED again in the service (restore of the previous row) | Q-C member remove freshness | n/a (this is the restore) |
| 2026-10-22 09:17 | Semantic model pbi-sales: role 'Customer Globex' filter changed from == "Globex" to == "Globex Inc" through Fabric updateDefinition as the SP (Contributor) | Q-C filter change freshness (no refresh) | updateDefinition again with == "Globex" (scratchpad upd.py 'Globex Inc' 'Globex'); check role members still 1 each in scan |
| 2026-10-22 09:17:23-09:17:32 | Throwaway Power BI workspace pbi-scratch-review (88bca422-6e99-4e87-aff3-8d05fd0a7648) by pbi-owner, pbi-viewer-norole added as Viewer then updated to Contributor, workspace deleted | checking which fields Update Group User needs (PR #5250 review) | nothing left (deleted, verified HTTP 200) |
| 2026-10-22 09:18 | Dataset pbi-sales refresh triggered (POST .../refreshes as pbi-owner) | Q-C: scan after refresh | n/a (data is inline, refresh is idempotent) |
| 2026-10-22 09:19 | Role 'Customer Globex' filter restored to == "Globex" (updateDefinition as SP); scan verifies filters + 1 member per role | restore of the filter row | n/a |
| 2026-10-22 09:19 | Cleanup: dataset Build grant for group pbi-sp-admin-api deleted; SP pbi-admin-reader removed from workspace pbi-sales-prod | end of API tests | n/a (restores README state) |
| 2026-10-22 09:20 | Dataset Build grant (group pbi-sp-admin-api) really removed via POST datasetUserAccessRight=None (DELETE returned 404 earlier) | cleanup | n/a |
| 2026-10-22 09:42 | Done: all API tests finished; state equals README (SP not in workspace, 4 settings as listed, roles 1 member + original filters); verify.py output equals verify-api.txt. Note: SP access lingered ~20 min after removal | end of TEAG-411 api tests | n/a |
| 2026-11-06 12:15 | User pbi-member@agnesdocumentingestion.onmicrosoft.com (usage location CZ, Power BI Pro licence; id + password in secrets/personas.env) | phase 2: a workspace Member persona | `m365 entra user remove --userName pbi-member@agnesdocumentingestion.onmicrosoft.com --force` |
| 2026-11-06 12:16 | Security group pbi-finance-readers (818559fa-85d2-47b2-a040-35c7e1e4f9cb), member: pbi-viewer-globex | phase 2 case 8: a group as an RLS role member | `m365 entra group remove --id 818559fa-85d2-47b2-a040-35c7e1e4f9cb --force` |
| 2026-11-06 12:19 | Workspace pbi-sales-prod: pbi-member added as Member; SP pbi-admin-reader (52d0754c-968e-4d0f-90c4-073c037e72af) added as **Contributor** (stays; needed for getDefinition). Script: scripts/setup_finance.py | phase 2 sync app needs Contributor; case 4 Member | DELETE https://api.powerbi.com/v1.0/myorg/groups/0196d19f-6124-427f-9650-989331703915/users/<upn or SP object id> as pbi-owner |
| 2026-11-06 12:22 | Semantic model pbi-finance (ccfc0c67-450d-42e3-9fff-f1b30dfd1598) in pbi-sales-prod, Import, from model/finance.bim (scripts/build_finance.py) through the Fabric API, refreshed. A first attempt failed (bidirectional security filter on Invoices_Orders is not allowed when Orders has RLS) and created nothing | phase 2 cases 1, 2, 3, 6, 7 | delete the semantic model (workspace list → pbi-finance → Delete) or the workspace |
| 2026-11-06 12:25 | RLS members of pbi-finance set in the service (Security page): Finance Enterprise = pbi-viewer-acme, Finance Large = pbi-viewer-initech, Finance Mixed = group pbi-finance-readers | role membership | removed with the model |
| 2026-11-06 12:40 | Power BI Pro trial c3705a24-ce7a-40d0-cba4-1c9dde9ca641 extended once by 30 days (clicked by Tomáš; free, no card): expires 2026-12-22, recurring billing still "Expires on December 23, 2026" (canceled at expiry). The extension cannot be repeated | Pro must last past the 2026-11-12..18 sync tests | none needed: it ends on its own on 2026-12-22 |

## Phase 2 test matrix (verified 2026-11-06, `verify-finance.txt`)

Both models read the same rows: `pbi-sales[Sales]` and `pbi-finance[Orders]` have the same OrderIDs 1001-1010 (same customer, date, amount, region). The customer column is `Sales[Customer Name]` in pbi-sales and `Orders[Client]` in pbi-finance (case 7).

Data: 1001 Acme EU 1200 · 1002 Acme EU 450 · 1003 Acme US 980 · 1004 Globex US 2300 · 1005 Globex US 150 · 1006 Globex EU 760 · 1007 Initech US 640 · 1008 Initech APAC 1890 · 1009 Umbrella EU 3100 · 1010 Umbrella APAC 220. Customers segment: Acme, Globex = Enterprise; Initech, Umbrella = SMB.

### Roles

| Model | Role | Table | Filter | Members | Case |
|---|---|---|---|---|---|
| pbi-sales | Customer Acme | Sales | `[Customer Name] == "Acme Corp"` | pbi-viewer-acme | 1 (`==` form) |
| pbi-sales | Customer Globex | Sales | `[Customer Name] == "Globex"` | pbi-viewer-globex | 1 |
| pbi-sales | Customer Initech | Sales | `[Customer Name] == "Initech"` | pbi-viewer-initech | 1 |
| pbi-finance | Finance Enterprise | Customers (dimension) | `[Segment] = "Enterprise"` | pbi-viewer-acme | 2: reaches Orders through Orders→Customers, single direction |
| pbi-finance | Finance Mixed | Orders | `([Client] IN {"Initech", "Umbrella"} && [Region] <> "APAC") \|\| ([Client] = "Acme Corp" && [Region] = "US")` | group pbi-finance-readers (= pbi-viewer-globex) | 1 (`=`, IN, `<>`, AND, OR) + 8 (group member; the scanner shows it as `obj:818559fa-…@<tenant>`, type Group) |
| pbi-finance | Finance Large | Orders | `[Amount] > 1000` | pbi-viewer-initech | 1: numeric filter, the sync must skip the role and alert |

Other model features in pbi-finance:
- `Orders_Regions` (Orders[Region] → Regions[Region]) has **bidirectional security filtering** (case 2: the sync must close Regions). Power BI refuses bidirectional security on a relationship whose one side has RLS, so it sits on a dimension without its own role.
- `Invoices_Orders` (Invoices[OrderID] → Orders[OrderID]), single direction: Invoices follow the Orders filter.
- `Targets` is loaded through a Power Query transform (`Table.SelectRows(Source, each [Year] = 2026)`): case 6, the sync must refuse it.
- Case 8, a guest member: **skipped**. It needs an invitation to a real external mailbox that someone redeems; the group member covers the "member is not a user" path.

### Persona → expected rows (Power BI ground truth, by row ID)

Workspace role in brackets. Viewers were checked with `impersonatedUserName` as pbi-owner; Contributor, Member and Owner with their own tokens.

| Persona | pbi-sales roles → Sales | pbi-finance roles → Orders | Union over the shared table (case 3) |
|---|---|---|---|
| pbi-viewer-acme (Viewer) | Customer Acme → 1001, 1002, 1003 | Finance Enterprise → 1001-1006 | 1001-1006 |
| pbi-viewer-globex (Viewer) | Customer Globex → 1004, 1005, 1006 | Finance Mixed (via group) → 1003, 1007, 1009 | 1003, 1004, 1005, 1006, 1007, 1009 |
| pbi-viewer-initech (Viewer) | Customer Initech → 1007, 1008 | Finance Large → 1001, 1004, 1008, 1009 (sync skips this role) | Power BI: 1001, 1004, 1007, 1008, 1009; with Finance Large skipped: 1007, 1008 |
| pbi-viewer-norole (Viewer) | none → `RLSNotAuthorizedForModel` | none → `RLSNotAuthorizedForModel` | nothing (case 5) |
| pbi-contributor (Contributor) | all 1001-1010 | all 1001-1010 | all (case 4) |
| pbi-member (Member) | all | all | all (case 4) |
| pbi-owner, TomasFejfar (Admin) | all | all | all (case 4) |

Other tables in pbi-finance, per persona:

| Persona | Customers | Invoices | Regions | Targets |
|---|---|---|---|---|
| pbi-viewer-acme | Acme Corp, Globex | I1, I2, I3 | EU, US | EU-2026, US-2026 |
| pbi-viewer-globex | all 4 | I4, I6 | EU, US | EU-2026, US-2026 |
| pbi-viewer-initech | all 4 | I1, I3, I5, I6 | APAC, EU, US | EU-2026, US-2026 |
| Contributor / Member / Admin | all 4 | I1-I7 | APAC, EU, US | EU-2026, US-2026 |

pbi-sales OrderLines per persona: acme 1-4, globex 5-8, initech 9-10; Products: all three for every persona in a role.

### Service principal pbi-admin-reader

- Workspace role: **Contributor** (changed from "not a member" for phase 2).
- Scanner (`admin/workspaces/getInfo`): both models with tables, each role's filter and members (raw: `scan-result-finance.json`).
- getDefinition (Fabric, TMSL): HTTP 200 for both models; model.bim has the role filters and each relationship's `securityFilteringBehavior`.
| 2026-11-06 13:45 | Report pbi-sales-report: definition re-applied from the spec (create_report.py now always runs updateDefinition; same visuals). Checked as pbi-viewer-acme in the headless browser: Sales 1001-1003, OrderLines 1-4, Products P1-P3 | skill PR #6742 review fix | n/a (same content) |
| 2026-11-09 | W24 spike (session teag-411-w24-spike): five throwaway workspaces `pbi-w24-probe` (one model `probe`, inline rows) created by pbi-owner and deleted in the same run (DELETE /groups/{id} → 200): ids 2dcf9fe1-…, 2a4de6c4-…, 7d7c2328-…, 852377b3-… (model create failed, deleted), 18c4d701-…. Purpose: measure Power BI text comparison on stored data. Nothing else changed | TEAG-411 W24 spike; report teag-411-planning/.scratch/w24-spike/REPORT.md §7 | n/a (deleted) |
| 2026-11-10 11:20-12:10 | Outside the tenant, for W33 (session teag-1344-rehearsal): Keboola project 6583 (agnes-dev-tf-test, us-east4 GCP, Snowflake): bucket in.c-pbi-rehearsal, typed tables accruals (10 rows = order rows 1001-1010 + service_line with "n/a" on 1002, 1005, 1008) and engagements (E1-E6); Storage token 6426303 read-only on that bucket (stored in Agnes dev vault, file secrets/keboola-6583-agnes-dev-token.*); Snowflake workspace 14636959, read-only storage access, key pair (secrets/snowflake-pbi-reader.*), user KBC_USE4_WORKSPACE_61702650, no network policy. Project feature allow-shared-snowflake-access set by Tomáš (needed: since 2026-01-07 Keboola forces the Keboola-IP-only policy otherwise). Two earlier workspaces (14636900, 14636916) deleted | Power BI reads Snowflake like at the client (Q56, Q60) | DELETE /v2/storage/workspaces/14636959; DELETE /v2/storage/tokens/6426303; DELETE /v2/storage/buckets/in.c-pbi-rehearsal?force=1 |
| 2026-11-10 12:05 | agnes.keboola.dev (not the tenant): connection 8d19320e-3618-46b3-81da-4ec613346a1d "Power BI rehearsal (TEAG-1344)" to project 6583; tables accruals, engagements registered server_only with deny rule `WHERE FALSE` | Agnes reads the same table (Q56) | agnes admin unregister-table accruals / engagements; agnes admin connection remove 8d19320e-3618-46b3-81da-4ec613346a1d |
| 2026-11-10 11:40 | W33 (asked by teag-1344-rehearsal, approved by Tomáš 2026-11-10): users pbi-partner, pbi-ws-group-user (+2 Pro trial licences, now 10 of 25) | W33 personas | m365 entra user remove --userName <upn> --force |
| 2026-11-10 11:42 | Apps: pbi-model-reader (appId 770a81b8-3215-41b1-b429-e782b99ef04f, SP 44bb702f-ea11-4920-a9ee-ee4e85e32d9f, certificate in secrets/pbi-model-reader.pem, no API permissions); agnes-dev-sso (appId 2767720c-edb6-4914-8071-915180792fc8, SP 97c6f4cc-c299-4158-b22e-81d6b12cb598, web redirect https://agnes.keboola.dev/auth/sso/callback, delegated openid email profile with admin consent, Assignment required = yes, assigned to the 9 pbi-* personas, secret in secrets/agnes-dev-sso.json) | W33: definition reader with a certificate, SSO app like the client's | m365 entra app remove --appId <appId> --force (removes consent and assignments) |
| 2026-11-10 11:44 | Groups: pbi-sp-model-readers 1e1a1498-5efe-43a2-b688-fca8f29f9d88 (member pbi-model-reader), pbi-ws-members c3c68db9-4859-46d5-8c0c-24c96390052f (member pbi-ws-group-user) | W33 | m365 entra group remove --id <id> --force |
| 2026-11-10 11:47 | Tenant setting "Service principals can call Fabric public APIs": groups pbi-sp-admin-api + pbi-sp-model-readers (was pbi-sp-admin-api only) | getDefinition as pbi-model-reader | remove pbi-sp-model-readers from the setting |
| 2026-11-10 11:50 | pbi-sales-prod access: pbi-admin-reader removed (was Contributor; now scanner only), pbi-model-reader Contributor, group pbi-ws-members Member, pbi-partner Viewer | W33: client shape | re-add pbi-admin-reader Contributor; DELETE Fabric workspaces/<id>/roleAssignments/<object id> for the others |
| 2026-11-10 11:51 | Model pbi-accruals 26bf22b2-7e8e-46c1-8ccf-65ca1c8b168f in pbi-sales-prod (Accruals, Engagements from Snowflake, ReplaceValue step, calculated columns Customer Key, Partner Key, 6 roles, members set in the UI); Fabric shareable cloud connection pbi-snowflake-reader ae96f90d-c08e-400b-abb1-b832929c3093 (Snowflake, KeyPair, user KBC_USE4_WORKSPACE_61702650, implementation 2.0) bound to it; refresh Completed | W33: model reading Snowflake | DELETE the model; DELETE https://api.fabric.microsoft.com/v1/connections/ae96f90d-c08e-400b-abb1-b832929c3093 |
| 2026-11-10 11:52 | Workspace pbi-other-prod 69525279-7a30-43d2-b9be-dbd93979a11f (pbi-owner Admin, Global Admin Admin, pbi-viewer-acme Viewer; no apps), model pbi-unmapped 50f1b9e7-4da6-4703-9c34-caeaf004d03f (role Ledger Acme, member pbi-viewer-acme) | W33: a model the definition reader cannot read (getDefinition 404 EntityNotFound; scanner lists it) | DELETE groups/69525279-7a30-43d2-b9be-dbd93979a11f as pbi-owner |
| 2026-11-10 12:05 | verify.py PASS, 138 checks (verify.txt) | spec and tenant agree | – |

## W33 test matrix (verified 2026-11-10, `verify.txt`)

pbi-accruals, rows by key, as Power BI returns them (all match `expected` in the spec):

| Persona | Roles | Accruals (order_id) | Engagements |
|---|---|---|---|
| pbi-viewer-acme | Accruals Acme | 1001-1003 | E1, E2 |
| pbi-viewer-globex | Accruals Globex, Accruals Key Umbrella | 1004, 1005, 1006, 1009, 1010 | E3, E4, E6 |
| pbi-viewer-initech | Accruals Initech, Partner Eva | all 10 | E1, E4, E5 |
| pbi-ws-group-user | Accruals Umbrella, but Member through pbi-ws-members | all | all |
| pbi-viewer-norole, pbi-partner | none | RLSNotAuthorizedForModel | RLSNotAuthorizedForModel |
| pbi-contributor, pbi-member, pbi-owner | – | all | all |

pbi-unmapped: getDefinition as pbi-model-reader returns 404 EntityNotFound; the scanner (pbi-admin-reader) lists the model, its role and member.
| 2026-11-10 12:04-12:20 | agnes.keboola.dev (not the tenant): external SSO set to the test tenant (preset entra, client 2767720c-edb6-4914-8071-915180792fc8 = app agnes-dev-sso, domains agnesdocumentingestion.onmicrosoft.com only), secret stored, enabled (Q59 = 1). Before: auth section {} (providers not pinned), SSO not configured. After: login-options google, password, sso; Google login still redirects to Google. The 9 pbi-* personas signed in once by SSO (headless): 9 Agnes accounts + 9 entra_oidc identities | personas sign in to dev (Q57) | `agnes admin sso set --disable` (instant), then `agnes admin sso delete`; `agnes admin sso unlink` + `agnes admin remove-user` for the 9 pbi-* accounts |
| 2026-11-11 | W34 S09 (asked by teag-411-planning): user rehearsal-nolink 050419a5-60be-4ec8-9f4e-22e4b6a112f5, no Pro licence (spec `licences.except`; still 10 of 25), assigned to agnes-dev-sso like every persona, never signs in to Agnes; added to role Accruals Acme of pbi-accruals in the UI (rls-members.cdp). Impersonated it sees Accruals 1001-1003 and Engagements E1, E2; sales and finance RLSNotAuthorizedForModel. verify.py PASS, 158 checks | an unlinked role member sees 0 rows in Agnes and no 403 | remove the member on the pbi-accruals Security page; m365 entra user remove --userName rehearsal-nolink@agnesdocumentingestion.onmicrosoft.com --force |
| 2026-11-12 10:03 | Role 'Accruals Acme' of pbi-accruals: member pbi-viewer-acme REMOVED in the service (Security page, as pbi-owner, session teag-1344-w07) | W07 PR 5: a removed role member loses the Agnes group and its rows (approved by Tomáš for the test tenant only) | add pbi-viewer-acme back to Accruals Acme (Security page); the next row restores it |
| 2026-11-12 10:05 | Role 'Accruals Acme' of pbi-accruals: member pbi-viewer-acme ADDED back (Security page, as pbi-owner, session teag-1344-w07); members again pbi-viewer-acme, rehearsal-nolink | restore of the 10:03 row | n/a (this is the restore) |
| 2026-11-12 10:27 | Role 'Accruals Acme' of pbi-accruals: security group pbi-finance-readers (818559fa-85d2-47b2-a040-35c7e1e4f9cb, member pbi-viewer-globex) ADDED as a role member (Security page, as pbi-owner, session teag-1344-w07) | W07 Q117: a group role member is left out alone, the role stays | remove pbi-finance-readers from Accruals Acme (Security page); the next row restores it |
| 2026-11-12 10:29 | Role 'Accruals Acme' of pbi-accruals: pbi-finance-readers REMOVED again (Security page, as pbi-owner, session teag-1344-w07); members again pbi-viewer-acme, rehearsal-nolink | restore of the 10:27 row | n/a (this is the restore) |
| 2026-11-12 10:52 | Guest user 'W07 test guest' 8cdfc70f-3bf2-4644-bbde-8ee7bc829f51 invited (Tomáš's work address, chosen and approved by Tomáš; no invitation e-mail sent; status PendingAcceptance), m365 entra user guest add, session teag-1344-w07 | W07 Q117: a guest role member is left out alone | `m365 entra user remove --id 8cdfc70f-3bf2-4644-bbde-8ee7bc829f51 --force`, then purge from deleted users |
| 2026-11-12 10:53 | Role 'Accruals Acme' of pbi-accruals: guest 'W07 test guest' (8cdfc70f-…) ADDED as a role member (Security page, as pbi-owner, session teag-1344-w07) | W07 Q117 guest case | remove the guest from Accruals Acme (Security page); a later row restores it |
| 2026-11-12 10:54 | Role 'Accruals Acme' of pbi-accruals: guest 'W07 test guest' REMOVED (Security page, as pbi-owner, session teag-1344-w07); members again pbi-viewer-acme, rehearsal-nolink | restore of the 10:53 row | n/a (this is the restore) |
| 2026-11-12 10:56 | Guest user 8cdfc70f-3bf2-4644-bbde-8ee7bc829f51 deleted (m365 entra user remove) and purged from the recycle bin (recyclebinitem remove), session teag-1344-w07 | restore of the 10:52 row | n/a (this is the restore) |
