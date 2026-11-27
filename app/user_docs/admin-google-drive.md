---
title: "Admin guide: Google Drive"
summary: How to sync the Google Docs of one Drive folder into a Collection with a service account, on a schedule, and what the sync does and does not cover.
section: For admins
order: 57
audience: admin
---

Use a service account to sync the Google Docs in one Google Drive folder into
a Collection. Collection permissions decide who can read and search the synced
documents in {{ brand }}. For a connection that checks what each reader can open
in Google Drive, see [Making files available](/documentation/files-and-access).

## What is synced

- Google Docs only, exported as plain text. Headings, tables, pictures and
  comments are not kept as such; a picture is not indexed. Sheets, Slides, PDFs
  and other files in the folder are skipped.
- One folder per connection. Sub-folders are read only when **recursive** is on.
- Every run reads the whole folder. A document whose text has not changed is
  left alone; a document that was removed from the folder, or trashed, is
  removed from the Collection.
- Each document keeps a link back to the Doc and takes its file name from the
  Doc's title.
- Documents are readable by whoever may read the Collection. Drive's own sharing
  settings are not copied.

## Set it up

1. **Create a service account.** In the Google Cloud console, create a project
   or pick one, enable the **Google Drive API** for it, then create a service
   account and add a JSON key. The key file is the credential: treat it like a
   password.
2. **Share the folder.** In Google Drive, share the folder with the service
   account's `client_email` (an address ending in `iam.gserviceaccount.com`) as
   a **Viewer**. A Shared Drive folder works the same way.
3. **Add the connection.** On [Data sources](/admin/data-sources), choose
   **Add source**, select **Google Drive** and continue. If **Connection method**
   appears, choose **Use a service account**. The service-account connection
   requires the Postgres app-state backend. If that backend is unavailable, the
   command line reports what is missing.

   - **Connect:** name the connection, paste the folder's link from the browser
     address bar (or its id), choose whether sub-folders are read, and paste the
     service account key. The key is stored encrypted and is never shown
     again. Only a Google service account key whose `token_uri` is
     `https://oauth2.googleapis.com/token` is accepted. The panel shows the
     account's email, the address the folder must be shared with. A key that
     cannot read the folder is refused and the key already stored stays in use.
   - **Destination:** pick the Collection that receives the documents, or create
     one, and choose how often to sync. A Collection that a Google Drive
     connection feeds is managed by it, so uploads by hand into it are refused.
     A new Collection is private to you: share it from the Library so people
     can find the documents.
   - **Save, test & sync** saves the connection, tests that the folder is
     readable by the account (naming the account to share it with when it is
     not), and starts the first sync. The result shows in the panel and in the
     connection's details.

   The same steps from the command line:

   ```bash
   agnes admin connection add --name team-handbook --source-type google_drive \
     --config '{"folder_id": "<folder id from its URL>", "collection_id": "<collection id>", "recursive": true}'
   agnes admin connection secret <connection-id> --from-file service-account-key.json
   agnes admin connection test <connection-id>
   ```

4. **Wait for the first run**, or start it now with **Sync now** in the
   connection's details in **Admin > Sources**, or from the command line:

   ```bash
   agnes admin jobs enqueue document-source-sync --payload '{"connection_id": "<connection-id>"}'
   ```

In the connection details, **Destination Collection** shows how many documents
in the Collection have been indexed. The total counts documents already in the
Collection. People who can manage sharing can select **Manage sharing** to see
who has access. While you watch a sync, the status follows that specific run
through completion, including first runs that take more than three minutes.

The connection's details show the folder, the Collection, the schedule, the time and
result of the last sync (added, updated, unchanged, removed, failed) and, when
the last run failed, why. **Edit** changes the folder, the Collection, the
schedule or the key, and keeps the sync history.

## Schedule

A connection syncs every 6 hours by default. Choose another schedule in the
panel (every hour, every 6 hours, every day at 03:00 UTC, or only when you start
it), or set `schedule` in its config from the command line: `every 1h`,
`daily 03:00`, a `cron` line, or `manual`. Runs must be at least 15 minutes apart. The scheduler looks
for due connections every 5 minutes, and at most 10 connections run each time.

Editing the connection keeps its sync history. Each connection's last run, its
result (added, updated, unchanged, deleted, failed) and its last error are kept
in the connection's `sync` setting.

## When something fails

A failed run, a missing key or a folder that is not shared opens one item in the
Inbox for every admin, and closes it on the next clean run (see
[Admin guide: built-in jobs](/documentation/admin-internal-job-alerts)). A
Google Doc with no text is skipped and is not an error.

If a run would remove more than half of the documents the connection has
synced (at least 10 of them), it stops without removing anything and says so.
That protects the Collection from a folder that was emptied or unshared by
mistake. The connection's details show the stopped run; when the folder really did
shrink, choose **Remove them and sync** and confirm. From the command line, start
one run that may remove them:

```bash
agnes admin jobs enqueue document-source-sync --payload '{"connection_id": "<connection-id>", "force": true}'
```

Deleting the connection stops the sync and leaves its documents in the
Collection. Delete them from the Collection if you do not want them.

## Known limits

- Google Docs only, as text. Nothing is read from Sheets, Slides or PDFs.
- A Doc that Google cannot export (for example, one over Google's export size
  limit) keeps the text it had at its last good run, and the sync reports it
  as an error that names the first such Doc.
- Every run exports every Doc again, so a very large folder is slow and uses the
  project's Drive API quota; use a longer schedule for it.
- The documents are searchable. The knowledge graph does not read them.
- A document moved between two folders of the same connection keeps its
  place; one moved out of the folder is removed.
