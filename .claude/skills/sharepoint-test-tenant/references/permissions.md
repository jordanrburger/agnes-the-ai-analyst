# Restricted folders and permission variety

Out of the box every file inherits its site's three SharePoint groups
(`<Site> Owners` full control, `Members` edit, `Visitors` read). Nothing in the
corpus has item-level permissions and the `hpc-*` groups have no members, so an
ACL test has nothing to find until you add some.

**Every step here changes access. Describe the exact change and get the user's
explicit go-ahead first. If Claude Code's permission check refuses, give the user
the commands to run; do not split or rephrase them to get past it.**

## Groups and a folder only they can see

1. Empty Entra security groups:
   `m365 entra group add --displayName SG-HR-PeopleData --mailNickname SG-HR-PeopleData --type security --description "…"`
2. The folder's list item id:
   `GET /drives/{drive}/root:/{folder path}?$select=sharepointIds` → `sharepointIds.listItemId`
3. Break inheritance **and clear** what it had, then grant back only the site
   owners and the new group:

```bash
WEB=https://<host>/sites/hpc-hr; LIST="/sites/hpc-hr/Shared Documents"
m365 spo listitem roleinheritance break --webUrl "$WEB" --listUrl "$LIST" --listItemId <id> --clearExistingPermissions --force
m365 spo listitem roleassignment add --webUrl "$WEB" --listUrl "$LIST" --listItemId <id> --groupName "Halvorsen People & HR Owners" --roleDefinitionName "Full Control"
m365 spo listitem roleassignment add --webUrl "$WEB" --listUrl "$LIST" --listItemId <id> --entraGroupId <group-id> --roleDefinitionName Edit
```

Keep the Owners grant, or only site-collection admins can manage the folder
afterwards. Verify with `GET /drives/{drive}/items/{id}/permissions`: the
inherited Members/Visitors entries must be gone.

Candidate folders in the corpus layout: `hr/People Data (Restricted)`,
`hr/Talent Acquisition`, `finance/Payroll (Restricted)`,
`finance/Management Reporting/Board Packs` (read-only group),
`legal/Contracts`, `sales/Sales Operations/Pricing`.

A corpus re-sync with `--prune` or `verify --delete-extra` after a layout change
deletes files and folders that moved, taking their permissions with them. Apply
permissions after the corpus layout is final, or re-apply them.

## What Agnes can read

`Sites.Read.All` crawls but probably cannot read `…/permissions`, so Agnes's ACL
snapshot needs `Sites.FullControl.All` (or `Sites.Selected` per site) on the
crawler app, and mirroring an Entra group into Agnes grants needs
`GroupMember.Read.All`. See `docs/sharepoint-extraction.md` → *SharePoint
permissions as metadata vs. mirrored access*.
