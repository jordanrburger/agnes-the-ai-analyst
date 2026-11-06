### Fixed
- **Google sign-in no longer fails with a Google error for people who granted wide access to another app in the
  same Google Cloud project.** With BigQuery passthrough on, sign-in and the BigQuery connect step asked Google to
  merge in every scope the person had granted any client in that project, and Google could answer with a 500. Both
  flows now ask only for the scopes they need, and the stored BigQuery credential records only those scopes.
