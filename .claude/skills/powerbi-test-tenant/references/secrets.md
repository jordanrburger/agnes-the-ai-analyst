# Where the test tenant's secrets live

The secrets of the test tenant agnesdocumentingestion.onmicrosoft.com are never in the
repository. They are files in `PBI_HOME/secrets/`, and a copy of each is a document in
1Password, vault "Engineering - ALL", titled
`TEAG-1344 PBI test tenant (agnesdocumentingestion) - <file name>` and tagged
`teag-1344` and `pbi-test-tenant`.

| File | What it is |
|---|---|
| `personas.env` | the personas' passwords and object ids |
| `pbi-admin-reader.json` | client secret of the scanner app |
| `pbi-model-reader.json`, `pbi-model-reader.pem` | app id and certificate of the definition reader app |
| `agnes-dev-sso.json` | client secret of the SSO app used by agnes.keboola.dev |
| `snowflake-pbi-reader.p8`, `.passphrase`, `.pub`, `.json` | key pair of the read-only Snowflake user the Power BI connection uses |
| `keboola-6583-agnes-dev-token.json`, `.txt` | read-only Storage token of the Keboola dev project 6583 |
| `admin.env` (from the SharePoint tenant's `secrets/`) | the Global Admin login |
| `breakglass.env` (from the SharePoint tenant's `secrets/`) | the break-glass Global Admin login |

Restore them on a new machine (signed in to the 1Password CLI) without printing them:

```bash
mkdir -p "$PBI_HOME/secrets" && chmod 700 "$PBI_HOME" "$PBI_HOME/secrets"
for f in personas.env pbi-admin-reader.json pbi-model-reader.json pbi-model-reader.pem \
  agnes-dev-sso.json snowflake-pbi-reader.p8 snowflake-pbi-reader.passphrase \
  snowflake-pbi-reader.pub snowflake-pbi-reader.json \
  keboola-6583-agnes-dev-token.json keboola-6583-agnes-dev-token.txt; do
  op document get "TEAG-1344 PBI test tenant (agnesdocumentingestion) - $f" \
    --vault "Engineering - ALL" --out-file "$PBI_HOME/secrets/$f"
  chmod 600 "$PBI_HOME/secrets/$f"
done
```

Write `PBI_HOME/sources.json` from [tenant.md](tenant.md#snowflake-source).
`admin.env` and `breakglass.env` go to the SharePoint tenant's `secrets/` folder the same way
([sharepoint-test-tenant](../../sharepoint-test-tenant/SKILL.md)). Then rerun
`create-personas.sh`, `setup_apps.py`, `setup-groups.sh` and `setup_workspace.py`: they
rebuild `directory.json` and `state.json` from the tenant and change nothing that already
matches the spec. Rerunning `setup_apps.py` does not create new secrets for apps whose
secret file already exists. A secret that is
rotated later must be uploaded to 1Password again.
