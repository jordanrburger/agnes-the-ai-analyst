---
name: powerbi-test-tenant
description: Build, extend and verify a Power BI test environment on a Microsoft 365 test tenant from one desired-state spec (spec/tenant.yaml) - Pro trial, shared-capacity workspaces with Import models under static row-level security, personas, groups, and a service principal for the admin, scanner and Fabric definition APIs - then prove what each persona and the service principal see. Use only when the user explicitly asks to set up, extend, verify or tear down a Power BI test environment, or to add a test case to it.
disable-model-invocation: true
allowed-tools: Bash, Read, Write, Edit, Grep, Glob
---

# powerbi-test-tenant

Builds the Power BI shape a typical client has: Pro workspaces on shared capacity
(not Premium or Fabric capacity), Import-mode semantic models whose tables are
filtered by static RLS roles, workspace Viewers, Contributors and Members, and an
app registration with no API permissions whose access comes from Power BI tenant
settings scoped to one security group and from its workspace role.

**The tenant is described by one file, [`spec/tenant.yaml`](spec/tenant.yaml)**:
licences, personas, apps, groups, tenant settings, workspaces with their access
list, models (tables with rows, Power Query steps, relationships, roles and role
members), reports, and the rows each persona must see. The scripts build the tenant
from it and `verify.py` compares the live tenant with it. Its format:
[references/spec.md](references/spec.md).

It runs on top of the tenant from `sharepoint-test-tenant`: the same rules, isolated
browser, m365 CLI login, `genpass.py` and `cdp.py`. Read that skill's *Rules that
are not optional* first; all five apply here.

Every command runs from the repository root with:

```bash
export TENANT_ID=<tenant guid> DOMAIN=<name>.onmicrosoft.com PBI_ADMIN_UPN=<global admin upn>
export PBI_HOME=${PBI_HOME:-$HOME/.local/share/agnes-powerbi/$TENANT_ID}
S=.claude/skills/powerbi-test-tenant/scripts
SP=.claude/skills/sharepoint-test-tenant/scripts
```

`PBI_HOME` (default `~/.local/share/agnes-powerbi/<tenant-id>/`, mode 0700) holds what
is specific to one tenant and never goes into the repository: `secrets/` (persona
passwords, the app's client secret), `directory.json` (object IDs of users, apps and
groups), `state.json` (workspace, model and report IDs), `model/` (generated
`.bim` files, the downloaded `.pbix`) and the verification evidence. Where the secrets are
backed up and how to restore them: [references/secrets.md](references/secrets.md). The
tenant itself (ids, admin accounts, how to sign in): [references/tenant.md](references/tenant.md). Record every
tenant change with its undo in a `TENANT_CHANGES.md` next to it, and in the tenant's
shared change log if it has one. A snapshot of the log for the tenant this spec
describes is in `spec/TENANT_CHANGES.md`; refresh it when you push, so teardown does not
depend on one machine.

## Spec first, then apply, then verify

The tenant never drifts from the spec. A new test case, from a planning session or
anyone else, goes in this order:

1. Change `spec/tenant.yaml`: the objects the case needs and the rows each persona
   must then see (`expected`).
2. Apply: run the steps below that the change touches. Every script is idempotent
   and changes only what differs from the spec.
3. Verify: `verify.py` must end with `PASS`. A failure is fixed in the tenant or in
   the spec, never left standing.
4. Log the tenant changes in `TENANT_CHANGES.md`, then commit the spec change through
   the repository's normal PR flow.

Never change the tenant by hand or by a one-off script without putting the change in
the spec in the same step; the next `verify.py` run would report it as drift.
The one exception is a role member a scenario needs only while it runs (a group or a
guest): [references/temporary-members.md](references/temporary-members.md).

## Steps

| # | What | How |
|---|---|---|
| 1 | Tenant with m365 CLI login | `sharepoint-test-tenant` steps 1–3. Security defaults off: the personas sign in with a password (`pbi.py`, `report-as-persona.cdp`) |
| 2 | Power BI Pro trial, no charge afterwards | [references/pro-trial.md](references/pro-trial.md). Manual: the user places the order and later extends the trial |
| 3 | Personas from `personas` | `$S/create-personas.sh`. Re-run it if a licence step failed: a user just created is sometimes not found for a few seconds |
| 4 | Admin licence | `m365 entra user license add --userName $PBI_ADMIN_UPN --ids <Pro skuId>` (ask the user first). Without a licence the admin portal sends the admin to a "Fabric free" self-sign-up form |
| 5 | Apps from `apps` | `.venv/bin/python $S/setup_apps.py`: app, service principal, secret or certificate (to `PBI_HOME/secrets/<app>.json`, a certificate's key and cert to `<app>.pem`), redirect URIs, delegated Graph permissions with admin consent, "Assignment required" and persona assignments. App registrations and admin consent need the user's go-ahead (SharePoint skill, rule 5) |
| 6 | Groups from `groups` | `$S/setup-groups.sh` (users and service principals as members) |
| 7 | Tenant settings from `tenant_settings` | [references/tenant-settings.md](references/tenant-settings.md) (browser) |
| 8 | Workspaces, access, models | `.venv/bin/python $S/setup_workspace.py`: creates what is missing, updates a model whose definition differs from the spec (Fabric `updateDefinition`), binds a model with Snowflake tables to a key-pair cloud connection, and refreshes it. Snowflake host, warehouse, database, schema, user and the key file paths come from `PBI_HOME/sources.json` ([references/spec.md](references/spec.md)) |
| 9 | RLS role members from each role's `members` | [references/rls-members.md](references/rls-members.md) (browser, per model) |
| 10 | Reports and `.pbix` | `.venv/bin/python $S/create_report.py` |
| 11 | Verify | `.venv/bin/python $S/verify.py`, [references/verify.md](references/verify.md) |
| 12 | Teardown | [references/teardown.md](references/teardown.md) |

## Points where the user acts

Auto mode refuses billing actions and some steps need a person. Ask the user, name
the step, and wait:

- Placing the Pro trial order (accepts the Microsoft Customer Agreement).
- Extending the trial: once per subscription, 30 days, free. Open the dialog in the
  isolated browser and let the user click *Extend trial*.
- Any purchase, licence quantity change or recurring billing change.
- An admin licence for the Global Admin, an app registration, admin consent for an
  API permission (the spec's `delegated` lists, approved for `agnes-dev-sso`).
- A sign-in that asks for MFA or a new password.

## Scripts

- `spec.py`: loads the spec (`PBI_SPEC` overrides the path), builds each model's TMSL
  (`model_bim`), compares definitions by tables, columns, Power Query expression,
  relationships with their security filtering and role filters (`shape`), and prints
  personas, groups, apps or a model's role members for the shell scripts.
- `common.sh`: sourced by the shell scripts. Needs `TENANT_ID` and `DOMAIN`, creates
  `PBI_HOME` and `secrets/` with umask 077, provides `require_tenant` (fails closed when
  the m365 CLI is signed into another tenant), `pro_sku`, `graph_id` and `record`
  (writes object IDs to `directory.json`).
- `create-personas.sh`, `setup_apps.py`, `setup-groups.sh`: idempotent; an existing user,
  app, service principal, credential, consent, assignment, group or membership is reused.
- `pbi.py`: tokens. Personas sign in with the password grant through the public Azure
  CLI client (pre-authorised for Power BI and Fabric); an app with its client secret
  or certificate (`pbi.sp_token(scope, app)`). `pbi.graph` calls Graph through the
  m365 CLI login. Both ask the `TENANT_ID` authority, so they cannot reach another tenant.
  Nothing prints a token or a secret.
- `build_model.py`: writes each model's `.bim` to `PBI_HOME/model/` for inspection;
  `setup_workspace.py` builds the same definition itself.
- `setup_workspace.py`: per workspace, as its `created_by` persona: creates it, sets the
  access list (users, the Global Admin from `PBI_ADMIN_UPN`, apps by service principal
  object ID, groups by object ID), creates or updates each model through the Fabric API,
  creates the Snowflake connection (Fabric `connections`, credential type `KeyPair`) and
  binds the model to it (`bindConnection`), and refreshes it.
  The Fabric API ignores role members (step 9).
- `create_report.py`: creates each report (PBIR-legacy `report.json`, one table visual
  per entry of `visuals`) and downloads its `.pbix` (`Export?downloadType=IncludeModel`).
- `verify.py`: compares the tenant with the spec and exits non-zero on any difference
  ([references/verify.md](references/verify.md)).
- `*.cdp`: snippets for `$SP/cdp.py` (stdin, `page` bound): `tenant-setting.cdp`,
  `rls-members.cdp`, `report-as-persona.cdp`.
- `headless-browser.sh`: a headless Chrome with its own profile on port 9334 for the
  persona loop, so no window opens on the user's screen. Single admin steps stay in
  the visible browser from `$SP/browser.sh`.

## Facts that decide test results

- Viewers have dataset permission Read without Build, so their own `executeQueries`
  call returns HTTP 404 `PowerBIEntityNotFound`. Their rows are seen through the
  report or through `impersonatedUserName`. Do not grant Build to make a test pass: it
  changes the persona.
- A Viewer in no role gets an error (`RLSNotAuthorizedForModel`, or "The report can't be
  viewed because the underlying dataset uses row-level security"), not an empty table.
- Contributor, Member and Admin are never filtered by RLS.
- With the three admin API settings on, the scanner returns each role's
  `filterExpression` and its members: a user as its UPN, a group as
  `obj:<group object id>@<tenant id>` with `memberType` Group.
- `getDefinition` needs the service principal to be at least Contributor on the
  workspace and *Service principals can call Fabric public APIs* on for it.
- Power BI refuses a relationship with bidirectional security filtering whose "one"
  side has its own RLS filter; put such a relationship on a dimension without a role.
- Several roles of one model add up: a persona in two roles sees the union of their rows.
- A tenant setting change can take up to about 15 minutes to apply.
- A user who gets a workspace role through a group only sees the workspace after Power
  BI picks up the group membership; for a new member that took about 10 minutes.
- The Power BI REST API cannot remove an app or a group from a workspace (`DELETE
  groups/<id>/users/<object id>` returns 404); the Fabric API can
  (`DELETE workspaces/<id>/roleAssignments/<assignment id>`). List the workspace's
  role assignments first and match `principal.id` to obtain the assignment's `id`.
- Power BI service reads Snowflake with a key pair only through connector implementation
  2.0 (`Snowflake.Databases(host, warehouse, [Implementation = "2.0"])`) and a shareable
  cloud connection; the dataset's own credential dialog does not offer it.
- An app that is not a member of a workspace gets an error from `getDefinition` on its
  models even with the Fabric API setting on, while the scanner still lists them.

## Finishing

Tell the user, in one list: the `verify.py` result, what changed in the tenant and in
the spec, the Pro trial end date and that recurring billing is off, and what is left
for them (a click from *Points where the user acts*, a reminder before the trial ends).
