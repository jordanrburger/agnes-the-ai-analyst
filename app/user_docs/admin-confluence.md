---
title: "Admin guide: Confluence Cloud"
summary: Sync pages from a Confluence Cloud space into a Collection with an Atlassian service account.
section: For admins
order: 58
audience: admin
---

Connect a Confluence Cloud space to a Collection. The service account syncs
the pages it can read. People with Collection access in {{ brand }} can search
those pages and open links to their originals in Confluence if Atlassian grants
them access. For access that follows each reader’s Atlassian permissions, see
[Making files available](/documentation/files-and-access).

## Connect a space

1. In Atlassian Administration, use a service account with access to Confluence.
   Give it read access to the space you want to sync. Create a scoped API token
   for the account with the `read:space:confluence` and `read:page:confluence`
   scopes.
2. In [Data sources](/admin/data-sources), choose **Add source**, select
   **Confluence Cloud** and continue. If **Connection method** appears, choose
   **Use a service account**. This method requires PostgreSQL.
3. Enter the site URL, Atlassian Cloud ID, numeric space ID, service account email
   and scoped API token. Find the Cloud ID in Atlassian Administration under
   **Apps → Sites and products**. Use the numeric space ID returned for the
   space by the [Confluence Spaces API](https://developer.atlassian.com/cloud/confluence/rest/v2/api-group-space/#api-spaces-get).
   The token is stored encrypted in the vault and is never shown again.
4. Choose a private, empty Collection you own and that no other connection
   uses. You can also create one from the setup panel where private creation is
   available. Choose a sync schedule or use the default of every six hours.
5. Choose **Save, test & sync**. The test verifies that the service account can
   read the space and its pages. The first run and later runs show in the
   connection’s details.
6. In the Library, share the Collection with the people or groups who should
   search its pages. Confluence permissions are not copied into {{ brand }}.

## Maintain the connection

Each sync reads current pages and retains links to the originals. Attachments
are outside this service-account sync. Use **Sync now** to start a run from the
connection’s details. To change the schedule or replace the token, choose
**Edit**. Use another connection and a separate Collection for a different
space or account.

In the connection details, **Destination Collection** shows how many documents
in the Collection have been indexed. The total counts documents already in the
Collection. People who can manage sharing can select **Manage sharing** to see
who has access. While you watch a sync, the status follows that specific run
through completion, including first runs that take more than three minutes.

If the space or its inventory cannot be read completely, existing documents
are kept. If a large number of previously synced pages disappear, check the
space and the service account’s access. When the pages really were removed,
use **Remove them and sync** in the connection details. It asks you to confirm
the removal from the Collection.
