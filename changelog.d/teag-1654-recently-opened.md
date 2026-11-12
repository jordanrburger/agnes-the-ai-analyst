### Added
- **Recently opened artifacts, private to each person.** With the new `artifact_recently_opened` switch on (off by
  default), each signed-in person keeps their own list of the artifacts they opened in the browser, on the reader page
  or the artifact page; opens through the CLI or an agent do not count. Only that person sees it, with
  `agnes artifact recent`, `GET /api/me/recent-artifacts`, the `artifact_recent` assistant tool or their own personal
  artifact agent; an artifact they can no longer open keeps only the title they saw. They can remove one entry
  (`agnes artifact recent remove`), clear the list (`agnes artifact recent clear`) and keep it shorter than the server
  limit (`agnes artifact recent retention --days N`), also while the switch is off. The new setting
  `retention.artifact_recent_opens_days` (default 90, 1 to 3650) bounds it and the daily retention prune applies it.
  See [Finding artifacts you opened recently](/documentation/artifact-recently-opened). Deploy with the migration
  (new table `artifact_recent_opens`, two columns on `user_preferences`).
