# Verify the tenant against the spec

```bash
set -o pipefail; (cd $S && ../../../../.venv/bin/python verify.py) | tee "$PBI_HOME/verify.txt"
```

It needs the m365 CLI signed into the tenant (Graph reads), `PBI_ADMIN_UPN`, and
`directory.json` and `state.json` from the setup scripts. Every line is `ok` or `FAIL`
with what it got and what the spec wants; the last line is `PASS` or `FAIL: <n>
difference(s)` and the exit code is non-zero on any difference. A workspace with a
`global_admin` entry requires `PBI_ADMIN_UPN`; verification stops if it is missing,
so an unknown administrator cannot be silently excluded from the comparison.

| Check | Source |
|---|---|
| Licence quantity, trial flag, end date | Graph `directory/subscriptions` |
| Apps: credential type, redirect URIs, "Assignment required", admin consent scopes, assigned users | Graph `applications`, `servicePrincipals/<id>/oauth2PermissionGrants`, `appRoleAssignedTo` |
| Group members, nothing more and nothing less | Graph `groups/<id>/members` for users and groups, plus `directoryObjects/<id>/memberOf` for each listed app: the member list hides service principals from the m365 CLI app, so an unlisted service principal in a group is not detected |
| Tenant settings: enabled, groups | Fabric `GET /v1/admin/tenantsettings` as the service principal |
| Workspace access list | `GET /groups/<id>/users` as the workspace creator |
| Each model's tables, columns (with calculated column expressions), Power Query expression, relationships (with security filtering), role filters | Fabric `getDefinition` (TMSL) as each `reads: definitions` app that is a workspace member, compared with the model built from the spec; in a workspace it is not a member of, the call must be refused (401, 403 or 404) |
| Each role's members | scanner `admin/workspaces/getInfo` as the `reads: scanner` app, per workspace; raw result of the last workspace in `scan-result.json` |
| Each persona's rows per table, by key | `executeQueries`: `via: impersonate` as the workspace creator with `impersonatedUserName`, `via: own` with the persona's token |
| A Viewer's own query | `PowerBIEntityNotFound` (HTTP 404, no Build) |

A 401/403 on an admin API right after changing a setting can be propagation: wait 15
minutes before debugging. A workspace role removed from the service principal can
also linger for about 20 minutes.

Not checked by the script: recurring billing (admin center → Billing → Your products
must say "Expires on <date>"), and the report view below.

## What each Viewer sees in the report

Headless, so no window opens on the user's screen:

```bash
$S/headless-browser.sh
for p in pbi-viewer-acme pbi-viewer-globex pbi-viewer-initech pbi-viewer-norole pbi-contributor; do
  PERSONA=$p M365_CDP_PORT=9334 M365_PROFILE=$HOME/.chrome-profiles/pbi-personas-headless \
    .venv/bin/python $SP/cdp.py < $S/report-as-persona.cdp
done | tee "$PBI_HOME/verify-report-views.txt"
```

Each persona signs in inside its own browser context, so sessions do not mix. It opens
the first report of the first workspace in `state.json`. A Viewer in a role sees only
the rows `expected` lists for that model; `pbi-viewer-norole` gets the banner "The
report can't be viewed because the underlying dataset uses row-level security (RLS)".
Screenshots land in `PBI_HOME/verify-<persona>.png`.
