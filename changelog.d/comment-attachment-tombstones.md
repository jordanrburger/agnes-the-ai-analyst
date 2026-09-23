### Added
- **A file support removes from a ticket now disappears from the reporter's
  thread.** The support-change push accepts an optional
  `removed_attachments` list of tracker attachment ids on each change. For
  each one, on that report only, the stored bytes are deleted and the file's
  slot reads "Removed by support" with its name, both for a file support sent
  and for one the reporter sent. Unknown or repeated ids are ignored. A file
  not fetched yet is never fetched.
- **The uploader can delete a file on their own comment before it reaches
  support** (`DELETE /api/issues/{issue_id}/uploads/{upload_id}`, a × on the
  file in the thread). Once the file may have reached the tracker the answer
  is `409 already_sent` with a pointer to ask support instead.

### Changed
- `GET /api/issues/{issue_id}` carries `removed_attachments` on each comment
  and `sent`, `removed` and `deletable` on each upload; the support-change
  push response and its audit row count `attachments_removed`. Postgres-only
  (migrations add `removed_at` to `issue_comment_attachments` and
  `issue_comment_uploads`, and `send_claimed_until` and `send_attempted_at` to the
  latter: the lease a file's send holds, and the record that a send was
  attempted, both of which the uploader's delete refuses on; and
  `removed_attachment_ids` to `issue_reports`, so a removal that arrives before
  an upload's tracker id is recorded still applies). **Deploy order:** this ships before the support
  intake starts sending `removed_attachments`; an older instance ignores the
  key, so removals sent to it are lost until the ticket is pushed again.
