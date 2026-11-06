### Added
- **Imported artifacts and pages keep their original dates (off by default).** Behind the rollout
  switch `confluence_import` (#6640), an artifact that came from an import lists, sorts and shows
  the date it was created and last changed at its source, until someone publishes a new version
  here. Every artifact row and page item carries `original_created_at`, `original_updated_at`,
  `last_edited_at`, `effective_created_at` and `effective_updated_at`; the web list and detail
  page, `agnes artifact list` and the MCP list use the effective dates, and comments on such an
  artifact lead with the imported author and date. A ZIP export keeps the dates (required
  capability `original_dates`, written only when an entry has one) and an archive that needs them
  is refused while the switch is off. Artifacts that were never imported are unchanged.
