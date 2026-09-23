### Added
- **Files attached to a comment now reach the support tracker**, inside the
  comment they belong to. Each file goes up first on its own request, then the
  comment follows naming them, so the pictures appear in the conversation
  rather than loose on the ticket. A reply is sent as soon as its last file
  lands instead of waiting for the retry worker.
- If one file is refused for good, the comment still goes with the others and
  the refused file is recorded as not delivered. A file that keeps failing
  transiently holds its comment back for a bounded number of attempts (it is
  given up only once the comment has actually been sent). Files the tracker
  reports it did not draw (`dropped_attachment_ids`) are recorded on the file
  as well.

### Changed
- The `support-sync` worker gained an upload phase between reports and
  comments, and reports `uploads_sent` in its summary. Postgres-only
  (migration `0139`: the send-queue index on `issue_comment_uploads`, built
  concurrently, and the `issue_comments.delivery_claimed_until` lease that lets
  only one delivery of a comment run at a time).
  **Deploy order:** the support intake must understand
  `op: "comment_attachment"` before this ships; an older one refuses it
  permanently.
- A file attached to a comment is stored and shown under a normalized name:
  path separators and control characters become `_`, and a name with nothing
  left becomes `attachment`. The support ticket carries the same name, where
  before the two could disagree.
