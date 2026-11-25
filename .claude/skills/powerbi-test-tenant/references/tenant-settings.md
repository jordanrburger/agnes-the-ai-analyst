# Power BI tenant settings scoped to one group

The admin portal needs a Power BI licence on the admin (*Steps* 4). Open
`https://app.powerbi.com/admin-portal/tenantSettings` in the isolated browser, then
record the current value of each setting before changing it: the undo is "set it
back to that value", not "switch it off". In a fresh tenant *Service principals can
call Fabric public APIs* is usually **Enabled for the entire organization**; scoping
it to the group narrows it for every other app in the tenant, so say so to the user.

For each setting:

```bash
SETTING="Service principals can access read-only admin APIs" \
  .venv/bin/python $SP/cdp.py < $S/tenant-setting.cdp
```

The snippet expands the setting, switches it on, picks *Specific security groups*,
adds `pbi-sp-admin-api` (`GROUP=` to add another group; the groups already there
stay) and clicks *Apply*. It prints the
setting's state line, which must read "Enabled for a subset of the organization".
The four settings:

- Service principals can access read-only admin APIs
- Enhance admin APIs responses with detailed metadata
- Enhance admin APIs responses with DAX and mashup expressions
- Service principals can call Fabric public APIs

The toggle's input is hidden behind a styled element, so the snippet clicks it with
`force=True`; a normal click times out. Changes can take about 15 minutes to reach
the APIs.
