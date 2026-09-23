### Added
- **A reporter can attach files to a comment on their own issue thread**, and
  see them there afterwards. Pick them, drop them on the reply box, or paste a
  screenshot straight into it; images render in place under the comment and
  anything else as a download link that names the file. Up to 5 files per
  comment, 3.5 MB each — over that the answer is email, which reaches the same
  place. Web only for now, and the files stay on this instance: nothing is
  forwarded to a support tracker yet.
- `POST /api/issues/{issue_id}/comments/{comment_id}/uploads` (raw body,
  `application/octet-stream`, `?filename=&media_type=`) and
  `GET /api/issues/{issue_id}/uploads/{upload_id}` — the reporter or an admin,
  each on a comment they wrote themselves. `POST /api/issues/{id}/comments`
  takes an optional `attachment_count` (default `0`) so the outbound mirror
  waits for the files instead of sending a comment that names pictures the
  tracker does not have. Postgres-only (migration `0137`,
  `issue_comment_uploads`), like the rest of issue reporting.
