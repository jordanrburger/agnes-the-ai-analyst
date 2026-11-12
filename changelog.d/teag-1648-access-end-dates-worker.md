### Added
- **Artifact owners are reminded before an access end date.** A background job
  runs every five minutes: it records each access end date that has passed as
  `artifact.access.ended` exactly once, and tells the artifact's current owner
  by email, Telegram (else Slack) and the inbox when a date is within
  `artifacts.access_end_reminder_hours` (default 72, `0` = off, editable in
  Server config). A date set closer than that is reminded on the next run; a
  date already passed gets no reminder; a changed date is reminded afresh.
