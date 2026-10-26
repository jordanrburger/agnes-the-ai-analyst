# Verify the environment

## APIs

```bash
.venv/bin/python $S/verify.py | tee "$PBI_HOME/verify-api.txt"
```

| Check | Expected |
|---|---|
| Viewer, own token, `executeQueries` | HTTP 404 "You cannot query the dataset" (no Build) |
| Contributor and owner, own token | Sales grouped by customer: Acme Corp 3, Globex 3, Initech 2, Umbrella 2 (10 orders); OrderLines 12; Products 3 |
| `pbi-owner` impersonating acme / globex / initech | Sales one row, only that customer, with 3 / 3 / 2 orders; OrderLines 4 / 4 / 2; Products 3 |
| impersonating norole | HTTP 401 `RLSNotAuthorizedForModel` |
| impersonating the Contributor | everything |
| service principal `GET /admin/groups?$expand=users` | 200; the workspace with its users, the service principal not among them |
| service principal non-admin `GET /groups` | 200, empty list |
| scanner `getInfo` with schema + expressions | each role's `filterExpression` and members |

A 401/403 on the admin API right after changing a setting can be propagation:
wait 15 minutes before debugging.

## What each Viewer sees in the report

Headless, so no window opens on the user's screen:

```bash
$S/headless-browser.sh
for p in pbi-viewer-acme pbi-viewer-globex pbi-viewer-initech pbi-viewer-norole pbi-contributor; do
  PERSONA=$p M365_CDP_PORT=9334 M365_PROFILE=$HOME/.chrome-profiles/pbi-personas-headless \
    .venv/bin/python $SP/cdp.py < $S/report-as-persona.cdp
done | tee "$PBI_HOME/verify-report-views.txt"
```

Each persona signs in inside its own browser context, so sessions do not mix. Expected:
the three role Viewers see only their customer in Sales and OrderLines and all three
Products; `pbi-viewer-norole` gets the banner "The report can't be viewed because the
underlying dataset uses row-level security (RLS)"; the Contributor sees everything.
Screenshots land in `PBI_HOME/verify-<persona>.png`.
