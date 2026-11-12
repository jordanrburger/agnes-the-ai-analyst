---
name: powerbi-test-tenant
description: Build a Power BI test environment on a Microsoft 365 test tenant - Pro trial, a shared-capacity workspace with an Import model under static row-level security, Viewer/Contributor personas, and a service principal for the admin and scanner APIs - then prove what each persona and the service principal see. Use only when the user explicitly asks to set up, verify or tear down a Power BI test environment.
disable-model-invocation: true
allowed-tools: Bash, Read, Write, Edit, Grep, Glob
---

# powerbi-test-tenant

Builds the Power BI shape a typical client has: a Pro workspace on shared capacity
(not Premium or Fabric capacity), one Import-mode semantic model whose fact table is
filtered by static RLS roles with single-user members, workspace Viewers and a
Contributor, and an app registration with no API permissions whose access comes
only from Power BI tenant settings scoped to one security group. The service
principal is never a workspace member; that is what tests of the admin and scanner
APIs need.

It runs on top of the tenant from `sharepoint-test-tenant`: the same rules, isolated
browser, m365 CLI login, `genpass.py` and `cdp.py`. Read that skill's *Rules that
are not optional* first; all five apply here.

Every command runs from the repository root with:

```bash
export TENANT_ID=<tenant guid> DOMAIN=<name>.onmicrosoft.com
export PBI_HOME=${PBI_HOME:-$HOME/.local/share/agnes-powerbi/$TENANT_ID}
S=.claude/skills/powerbi-test-tenant/scripts
SP=.claude/skills/sharepoint-test-tenant/scripts
```

`PBI_HOME` (default `~/.local/share/agnes-powerbi/<tenant-id>/`, mode 0700) holds
`secrets/` (persona passwords, the app's client secret), `state.json` (workspace,
model and report IDs), `model/` (`model.bim`, the downloaded `.pbix`) and the
verification evidence. Record every tenant change with its undo in a
`TENANT_CHANGES.md` next to it, and in the tenant's shared change log if it has one.

## What it builds

| Object | Shape |
|---|---|
| Licences | Power BI Pro trial, 25 licences, 1 month, no auto-renewal |
| Personas | `pbi-owner` (workspace Admin, creates everything), `pbi-viewer-acme`, `pbi-viewer-globex`, `pbi-viewer-initech` (Viewer + one RLS role each), `pbi-viewer-norole` (Viewer, no role), `pbi-contributor` (Contributor); each has a Pro licence |
| Workspace | `pbi-sales-prod`, shared capacity |
| Model | `pbi-sales`, Import, data inline in M (`#table`), no gateway or credentials. `Sales` (filter column `Customer Name`, customers Acme Corp, Globex, Initech, Umbrella), `OrderLines` (no `Customer Name`, many-to-one to `Sales`, so RLS reaches it through the relationship), `Products` (dimension of `OrderLines`, RLS does not reach it) |
| Roles | `Customer Acme` = `[Customer Name] == "Acme Corp"`, `Customer Globex`, `Customer Initech`, all on `Sales` |
| Report | `pbi-sales-report`, three table visuals, so a Viewer's rows can be seen |
| App | `pbi-admin-reader`, no API permissions, client secret; its service principal is in security group `pbi-sp-admin-api` |
| Tenant settings | scoped to `pbi-sp-admin-api`: *Service principals can access read-only admin APIs*, *Enhance admin APIs responses with detailed metadata*, *Enhance admin APIs responses with DAX and mashup expressions*, *Service principals can call Fabric public APIs* |

## Steps

| # | What | How |
|---|---|---|
| 1 | Tenant with m365 CLI login | `sharepoint-test-tenant` steps 1–3. Security defaults off: the personas sign in with a password (`pbi.py`, `report-as-persona.cdp`) |
| 2 | Power BI Pro trial, no charge afterwards | [references/pro-trial.md](references/pro-trial.md) (browser, the user places the order) |
| 3 | Personas | `GENPASS` is taken from the SharePoint skill: `$S/create-personas.sh`. Re-run it if a licence step failed: a user just created is sometimes not found for a few seconds |
| 4 | Admin licence | `m365 entra user license add --userName <global admin> --ids <Pro skuId>` (ask the user first). Without a licence the admin portal sends the admin to a "Fabric free" self-sign-up form |
| 5 | App, service principal, group | `$S/setup-sp.sh` (secret to `PBI_HOME/secrets/pbi-admin-reader.json`). App registrations need the user's go-ahead (SharePoint skill, rule 5) |
| 6 | Tenant settings | [references/tenant-settings.md](references/tenant-settings.md) |
| 7 | Model and workspace | `.venv/bin/python $S/build_model.py`, then `PBI_ADMIN_UPN=<global admin> .venv/bin/python $S/setup_workspace.py` |
| 8 | RLS role members | [references/rls-members.md](references/rls-members.md) (browser) |
| 9 | Report and `.pbix` | `.venv/bin/python $S/create_report.py` |
| 10 | Verify | [references/verify.md](references/verify.md) |
| 11 | Teardown | [references/teardown.md](references/teardown.md) |

## Scripts

- `common.sh`: sourced by the shell scripts. Needs `TENANT_ID` and `DOMAIN`, creates
  `PBI_HOME` and `secrets/` with umask 077, provides `require_tenant` (fails closed when
  the m365 CLI is signed into another tenant) and `pro_sku`.
- `create-personas.sh`, `setup-sp.sh`: idempotent; an existing user, app, service
  principal, group or membership is reused.
- `pbi.py`: tokens. Personas sign in with the password grant through the public Azure
  CLI client (pre-authorised for Power BI and Fabric); the service principal with its
  client secret. Both ask the `TENANT_ID` authority, so they cannot reach another tenant.
  Nothing prints a token or a secret.
- `build_model.py`: writes `model.bim` (TMSL). The role `members` in it are kept for
  completeness but the Fabric API ignores them (step 8).
- `setup_workspace.py`: creates the workspace as `pbi-owner`, adds the members, creates
  the model through the Fabric API (`POST /v1/workspaces/{id}/semanticModels` with
  `model.bim` + `definition.pbism`), refreshes it.
- `create_report.py`: creates the report (PBIR-legacy `report.json`) and downloads the
  `.pbix` (`Export?downloadType=IncludeModel`).
- `verify.py`: per persona, `executeQueries` with its own token and through `pbi-owner`
  with `impersonatedUserName`; then the service principal's admin API, its non-admin
  workspace list and a scanner run (`scan-result.json`).
- `*.cdp`: snippets for `$SP/cdp.py` (stdin, `page` bound): `tenant-setting.cdp`,
  `rls-members.cdp`, `report-as-persona.cdp`.
- `headless-browser.sh`: a headless Chrome with its own profile on port 9334 for the
  persona loop, so no window opens on the user's screen. Single admin steps stay in
  the visible browser from `$SP/browser.sh`.

## Facts that decide test results

- Viewers have dataset permission Read without Build, so their own `executeQueries`
  call returns HTTP 404 "You cannot query the dataset". Their rows are seen through the
  report or through `impersonatedUserName`. Do not grant Build to make a test pass: it
  changes the persona.
- A Viewer in no role gets an error (`RLSNotAuthorizedForModel`, or "The report can't be
  viewed because the underlying dataset uses row-level security"), not an empty table.
- Contributor, Member and Admin are never filtered by RLS.
- With the three admin API settings on, the scanner returns each role's
  `filterExpression` and its members (UPN, object id).
- A tenant setting change can take up to about 15 minutes to apply.

## Finishing

Tell the user, in one list: tenant, workspace/model/report IDs, personas and what each
saw, the app ID and the path of its secret, the four settings and their previous
values, the Pro trial end date and that recurring billing is off, and what is left for
them (1Password, a reminder before the trial ends).
