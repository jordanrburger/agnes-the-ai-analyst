### Added
- **A report the support tracker declines comes back to the coordinators**
  (behind the `issue_triage` switch and an enabled rubric), where until now it
  was resolved. The tracker's push may carry `declined` (reason, who, when):
  Agnes then applies support's replies, keeps the report open, assigns it to
  the default responder with the decline reason in its staff-only assignment
  history, clears the tracker link (the key stays in the report's history)
  and releases the key, so the report is never filed again and every later
  push for that key is listed as ignored with reason `released`. With the
  switch or the rubric off the report resolves as before. See
  `docs/issue-reporting.md`.
