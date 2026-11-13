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
3. For the browser steps (tenant settings, RLS role members), start the isolated admin
   browser (`M365_PROFILE=<new profile dir> $SP/browser.sh`) and sign in there as the
   Global Admin once; the profile keeps the session.

Use the break-glass account only when the Global Admin cannot sign in.
