# Teardown

Deleting a tenant takes **about five weeks after the last cancellation**, not an
afternoon. Entra → Overview → Manage tenants → Delete shows a checklist that stays
red until every item clears:

| Blocker | Action | Wait |
|---|---|---|
| M365 E3 subscription | Cancel (or let it expire with recurring billing off). In the new billing UI it cannot be deleted, only reactivated; the checklist's "Store for Business" advice is a dead end. Microsoft removes it. | ~30 days |
| Azure subscription (if one was created) | Cancel, then Delete. For the checklist to see it, turn on Entra → Properties → *Access management for Azure resources*, and off again afterwards. | 3 days |
| Enterprise applications | Delete the service principals, including consents for third-party apps. | — |
| Self-service products | Power Automate Free and similar, from the checklist. | — |
| Users, groups, apps | Delete all except the admin doing the deletion; empty the recycle bins (deleted users, groups, applications). | — |

Before deleting, save what is worth keeping (tenant ID, app IDs, site structure).
Afterwards remove everything that points at the tenant: Agnes SharePoint
connections, `config/targets/<name>.yaml` in the corpus repo, `SECRETS_DIR`,
1Password items, calendar reminders.
