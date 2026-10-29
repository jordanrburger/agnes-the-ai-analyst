# Teardown

Undo in this order, logging each step:

1. Workspace: `DELETE https://api.powerbi.com/v1.0/myorg/groups/<workspace_id>` as
   `pbi-owner` (removes the model, the report and the role members).
2. Tenant settings: each back to the value recorded before the change.
3. `m365 entra app remove --appId <appId> --force`; delete `PBI_HOME/secrets/pbi-admin-reader.json`.
4. `m365 entra group remove --id <pbi-sp-admin-api id> --force`.
5. `m365 entra user remove --userName <upn> --force` for each persona (frees the licence),
   then purge them from deleted users.
6. Remove the Pro licence from the Global Admin.
7. Billing → Your products → Power BI Pro: it must still say "Expires on <date>"; cancel
   it if the trial is no longer needed.

Deleting the whole tenant is in the SharePoint skill's teardown reference.
