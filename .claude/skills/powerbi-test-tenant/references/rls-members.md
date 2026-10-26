# RLS role members

The Fabric API creates the roles and their filters from `model.bim` but drops the
role members, and the Power BI REST API has no call to set them on a shared-capacity
model. Add them in the service, the way a client does after publishing a `.pbix`:

1. In the isolated browser, signed in as `pbi-owner` or the workspace Admin, open the
   workspace list, the `pbi-sales` row → *More options* → *Security*. The direct
   `/datasets/<id>/rls` URL fails with "Failed to get access request info"; the menu
   leads to `/groups/<ws>/rowlevelsecurity/<n>`.
2. Run `.venv/bin/python $SP/cdp.py < $S/rls-members.cdp`. Per role it adds the
   persona and clicks *Save* (switching roles with unsaved changes opens a "Unsaved
   changes to RLS" dialog), then reloads and prints each role's members.

Expected: `Customer Acme: pbi-viewer-acme`, `Customer Globex: pbi-viewer-globex`,
`Customer Initech: pbi-viewer-initech`. `pbi-viewer-norole` stays in no role.
