# The test tenant

The tenant this spec describes. No passwords here: they are in
[secrets.md](secrets.md).

| What | Value |
|---|---|
| Tenant id | a1c68dba-2c2c-4ecb-a279-2f516c762586 |
| Domain | agnesdocumentingestion.onmicrosoft.com |
| SharePoint host | agnesdocumentingestion.sharepoint.com |
| Global Admin | TomasFejfar@agnesdocumentingestion.onmicrosoft.com, password in `admin.env` |
| Break-glass Global Admin | breakglass@agnesdocumentingestion.onmicrosoft.com, no licence, password in `breakglass.env` |
| CLI for Microsoft 365 app | appId 449ddcbc-196a-4a3a-ab4b-7efc3ab5863e, public client, delegated permissions, admin-consented |
| Security defaults | off (Tomáš's decision 2026-10-16: test data only), so personas sign in with a password and no MFA |

The same tenant also holds the SharePoint test corpus and its research objects; the
[sharepoint-test-tenant](../../sharepoint-test-tenant/SKILL.md) skill covers those. Do
not change objects that are not prefixed `pbi-` or listed in this skill's spec.

## Sign in

1. Restore `admin.env` from 1Password ([secrets.md](secrets.md)).
2. Log the CLI in to the tenant with the tenant's own CLI app:

   ```bash
   m365 login --authType deviceCode --appId 449ddcbc-196a-4a3a-ab4b-7efc3ab5863e \
     --tenant a1c68dba-2c2c-4ecb-a279-2f516c762586
   ```

   Open the device-code page and sign in as the Global Admin with the password from
   `admin.env`. Check with `m365 tenant id get`: it must print the tenant id above;
   every script here stops when it does not.
3. For the browser steps (tenant settings, RLS role members), export the profile for
   the whole shell, so `browser.sh` and every later `cdp.py` call use the same one
   (`cdp.py` refuses a browser started with another profile), start the isolated admin
   browser and sign in there as the Global Admin once; the profile keeps the session:

   ```bash
   export M365_PROFILE=$HOME/.chrome-profiles/m365-trial-agnes
   $SP/browser.sh
   ```

Use the break-glass account only when the Global Admin cannot sign in.

## Snowflake source

`setup_workspace.py` needs `PBI_HOME/sources.json` for the models that read Snowflake
(format in [spec.md](spec.md)). The values for this tenant (none are secrets; the key and
passphrase files come from 1Password):

```json
{"snowflake": {"host": "rl74503-com_keboola_gcp_us_east4.snowflakecomputing.com",
  "warehouse": "KEBOOLA_SMALL", "database": "KBC_USE4_6583", "schema": "in.c-pbi-rehearsal",
  "user": "KBC_USE4_WORKSPACE_61702650",
  "private_key": "secrets/snowflake-pbi-reader.p8",
  "passphrase": "secrets/snowflake-pbi-reader.passphrase",
  "connection": "pbi-snowflake-reader"}}
```

The user is a read-only Keboola workspace of the dev project 6583.
