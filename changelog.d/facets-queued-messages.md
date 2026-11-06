### Fixed
- **Session analysis now reads messages people send while Claude Code is
  busy.** A correction typed mid-task is saved in the uploaded Claude Code
  transcript only as a queued attachment, and analyst facets skipped it.
  Facets now read it as the person's message. A queued message from another
  agent session is shown to the model as `other_session`: it is never counted
  as the person's words or used as evidence for a memory signal. Sessions
  already analysed are re-read only when their transcript changes. Sessions
  rebuilt from session telemetry still miss these messages.
