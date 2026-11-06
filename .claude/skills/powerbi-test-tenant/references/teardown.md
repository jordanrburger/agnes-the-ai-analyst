# Teardown

Undo in this order, logging each step. Object IDs are in `PBI_HOME/directory.json`
and `state.json`.

1. Each workspace: `DELETE https://api.powerbi.com/v1.0/myorg/groups/<workspace id>` as
   its `created_by` persona (removes the models, reports and role members).
2. Tenant settings: each back to its `before` value in the spec.
3. For each app: `m365 entra app remove --appId <appId> --force`; delete
   `PBI_HOME/secrets/<app>.json`.
4. For each group: `m365 entra group remove --id <group id> --force`.
5. `m365 entra user remove --userName <upn> --force` for each persona (frees the licence),
   then purge them from deleted users.
6. Remove the Pro licence from the Global Admin.
7. Billing → Your products → Power BI Pro: it must still say "Expires on <date>"; cancel
   it if the trial is no longer needed.

Deleting the whole tenant is in the SharePoint skill's teardown reference.
