### Fixed
- **A file support attached that will not arrive is now named in the issue
  thread instead of showing as a broken picture.** On `/me/issues` and
  `/admin/issues`, a file the instance gave up fetching (over the 50 MB
  ceiling, refused by the tracker, or failing for about two days) shows its
  name with "Not available", and one not fetched yet shows its name with "On
  its way" until the file lands, the way a file support removed already
  shows. Each comment of `GET /api/issues/{issue_id}` carries the new
  `unavailable_attachments` and `pending_attachments` lists. See
  `docs/issue-reporting.md`, "What the thread shows for a file that is not
  here".
