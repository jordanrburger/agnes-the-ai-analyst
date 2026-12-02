# The tenant spec

[`spec/tenant.yaml`](../spec/tenant.yaml) is the desired state of the test tenant. It
holds no secrets and nothing specific to one tenant: object IDs, the domain and
passwords live in `PBI_HOME`. Names (users, apps, groups) are short names; the
scripts add `@$DOMAIN` to a user.

| Key | What it holds | Applied by | Checked by `verify.py` |
|---|---|---|---|
| `licences` | SKU, trial or paid, quantity, end date, recurring billing, whether the one trial extension is used | the user (pro-trial.md) | quantity, trial flag and end date through Graph `directory/subscriptions`; recurring billing only in the admin center |
| `personas` | user names; each gets a Pro licence unless `licences[].except` lists it (a role member who never signs in) | `create-personas.sh` | through the rows they see, and each licence through Graph `licenseDetails` |
| `apps` | app registrations: `credential` (`secret` or `certificate`), `reads` (`scanner`: the app `verify.py` uses for admin APIs; `definitions`: the app it uses for `getDefinition`), and for a sign-in app `redirect_uris`, `delegated` Graph permissions, `admin_consent`, `assignment_required`, `assigned_to: personas` | `setup_apps.py` | credential type, redirect URIs, assignment required, admin consent scopes and assigned users through Graph; the scanner and getDefinition calls they make |
| `groups` | security groups and their members (`users`, `apps`) | `setup-groups.sh` | membership of every listed member |
| `tenant_settings` | Power BI tenant settings, the groups they are enabled for, the value before the change (the undo) | browser (tenant-settings.md) | enabled and group list through the Fabric admin API |
| `workspaces[].access` | workspace roles: `user`, `app`, `group`, or `global_admin: true` (the admin from `PBI_ADMIN_UPN`) | `setup_workspace.py` | the full access list, nothing more and nothing less; for a `definitions` app not in the list, that `getDefinition` is refused |
| `workspaces[].models[].tables` | columns (`int64`, `string`, `double`, `date`), rows, the key used to compare rows, optional `power_query_steps` (M steps after `Source`, or after `Data` for a Snowflake table) and then `keys_after_steps`, optional `calculated_columns` (`name`, `type`, DAX `expression`), optional `source: {snowflake: <table>}` | `setup_workspace.py` | tables, columns (with calculated column expressions) and the Power Query expression through getDefinition |
| `workspaces[].models[].relationships` | `from: Table.Column` (many side), `to: Table.Column` (one side), `security: bothDirections` for bidirectional security filtering | `setup_workspace.py` | through getDefinition |
| `workspaces[].models[].roles` | role name, the table it filters, the DAX filter, `members` (`users`, `groups`) | `setup_workspace.py` (role and filter), browser (members, rls-members.md) | filters through getDefinition, members through the scanner |
| `workspaces[].reports` | report name, model, one table visual per table | `create_report.py` | not checked; `report-as-persona.cdp` shows it |
| `expected` | per persona: `via: impersonate` (owner with `impersonatedUserName`) or `own` (own token), then per model either a table → key list map, `all`, or an error code such as `RLSNotAuthorizedForModel` | – | every table of every model listed for the persona; a Viewer's own token must get `PowerBIEntityNotFound` |

`sync` entries on a table, relationship or role say what the Agnes sync is expected
to do with it (refuse, close, skip and alert). Power BI ignores them; they are there
for the tests that compare the sync's result with `expected`.

A table with `source: {snowflake: <table>}` is loaded from Snowflake instead of inline
rows; its `rows` are what the Snowflake table holds, and the rows are loaded there
outside this skill. The account-specific values live in `PBI_HOME/sources.json`, not
in the spec:

```json
{"snowflake": {"host": "<account>.snowflakecomputing.com", "warehouse": "<warehouse>",
  "database": "<database>", "schema": "<schema>", "user": "<user with read-only access>",
  "private_key": "secrets/<encrypted PKCS8 key>.p8", "passphrase": "secrets/<file>",
  "connection": "<Fabric connection display name>"}}
```

`setup_workspace.py` recreates the connection when its host or warehouse differs from
this file. It cannot read the stored credentials back, so after a key or user change
delete the connection (teardown.md) and run it again.

`same_rows_as` marks a table that holds the same rows as a table of another model
(the same warehouse table read by two models). Write its rows with a YAML anchor so
they cannot differ.

## Adding a test case

1. Add the objects: a role to an existing model, a table, a relationship, a new model,
   a persona or a group. Prefer reusing personas: every new persona takes a licence.
2. Add or change the `expected` rows of every persona the change affects. Work them
   out from the data, not from what Power BI returns after applying; `verify.py` is
   the check that the two agree.
3. Apply the steps it touches (SKILL.md, *Steps*), then run `verify.py` until it says
   `PASS`.
