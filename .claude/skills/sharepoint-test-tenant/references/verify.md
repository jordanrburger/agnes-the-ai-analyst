# Test site and smoke test

A Microsoft 365 group gets a team site with a document library automatically,
and that is all a crawler needs. `m365 spo site add` is not needed.

```bash
m365 entra m365group add --displayName "Agnes Test" --mailNickname agnes-test \
  --description "SharePoint crawler test site" --visibility Private --welcomeEmailDisabled
```

Do **not** pass `--owners <yourself>`: the signed-in admin is added as owner
automatically and naming them again fails with "One or more added object
references already exist" *after* the group is created. Provisioning takes a
minute or two; poll
`m365 request --url "https://graph.microsoft.com/v1.0/sites/<host>:/sites/agnes-test"`
until it returns an `id`.

Then prove both apps work and are separated:

```bash
TENANT_ID=… SP_HOST=<t>.sharepoint.com SP_SITE=agnes-test \
  .venv/bin/python .claude/skills/sharepoint-test-tenant/scripts/smoke.py
```

| Check | Expected |
|---|---|
| crawler GET site, drives, delta | 200 |
| crawler PUT a file | **403** |
| loader PUT the same URL | **201** |
| loader DELETE it | 204 |

A crawler 403 alone proves nothing: missing consent, a permission that has not
propagated yet, or the wrong drive all look the same. Only the 403/201 pair on
one URL shows the read-only app really is read-only. A fresh admin consent can
take a few minutes; retry once before debugging.
