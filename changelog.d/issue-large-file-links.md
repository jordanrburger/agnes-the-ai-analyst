### Changed
- **Issue replies take files up to 50 MB, and a file over 3.5 MB reaches
  support as a 30-day download link.** Up to 3.5 MB a file still crosses to the
  support tracker as an attachment. A larger one stays on the instance, shows
  in the reporter's thread as usual, and the copy of the comment sent to the
  tracker starts with a link to it that needs no login and expires 30 days
  after the send. Links need the instance's public URL (`PUBLIC_URL`,
  `server.public_url` or the deployed base URL) to be `https`; without one the
  limit stays 3.5 MB, and `GET /api/issues/{id}` reports the current limit as
  `max_upload_bytes`. Over 50 MB a file is refused ("that file
  is over 50 MB, too large to attach here"), with no alternative offered. See
  `docs/issue-reporting.md`.

### Added
- **`GET /api/issue-file-links/{issue_id}/{upload_id}/{expires}/{signature}`**,
  the signed download behind those links: HMAC-SHA256 over the report, the
  upload and the expiry; bad, expired and deleted links all answer `404`;
  always served as an attachment; every download is audit-logged as
  `issue.file_link_download`.
