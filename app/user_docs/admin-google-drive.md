---
title: "Admin guide: Google Drive"
summary: How to sync the Google Docs of one Drive folder into a Collection with a service account, on a schedule, and what the sync does and does not cover.
section: For admins
order: 57
audience: admin
---

This page takes an admin from nothing to a Collection that mirrors the Google
Docs in one Google Drive folder, so people and agents can search them like any
other document in {{ brand }}.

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
3. **Pick or create the Collection** that should receive the documents, and
   note its id. A Collection that a Google Drive connection feeds is managed by
   it, so uploads by hand into it are refused.
4. **Add the connection.** The server needs the `gdrive` extra (`agnes[gdrive]`,
   or an image that includes it); without it adding the connection answers
   with a message naming the missing packages. It also needs the Postgres
   app-state backend.

   ```bash
   agnes admin connection add --name team-handbook --source-type google_drive \
     --config '{"folder_id": "<folder id from its URL>", "collection_id": "<collection id>", "recursive": true}'
   agnes admin connection secret <connection-id> --from-file service-account-key.json
   agnes admin connection test <connection-id>
   ```

   The key is stored encrypted and is never shown again. Only a Google
   service account key whose `token_uri` is `https://oauth2.googleapis.com/token`
   is accepted. The test names the account the folder must be shared with when
   Drive refuses it.
5. **Wait for the first run**, or start it now:

   ```bash
   agnes admin jobs enqueue document-source-sync --payload '{"connection_id": "<connection-id>"}'
   ```

## Schedule

A connection syncs every 6 hours by default. Set `schedule` in its config to
change it: `every 1h`, `daily 03:00`, a `cron` line, or `manual` to sync only
when you start it. Runs must be at least 15 minutes apart. The scheduler looks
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
mistake. When the folder really did shrink, start one run that may remove them:

```bash
agnes admin jobs enqueue document-source-sync --payload '{"connection_id": "<connection-id>", "force": true}'
```

Deleting the connection stops the sync and leaves its documents in the
Collection. Delete them from the Collection if you do not want them.

## Known limits

- Google Docs only, as text. Nothing is read from Sheets, Slides or PDFs.
- A Doc that Google cannot export (for example, one over Google's export size
  limit) comes back empty and is skipped without an error; it keeps the text it
  had at its last good run.
- Every run exports every Doc again, so a very large folder is slow and uses the
  project's Drive API quota; use a longer schedule for it.
- The knowledge graph does not read these documents yet; search does.
- A document moved between two folders of the same connection keeps its
  place; one moved out of the folder is removed.
