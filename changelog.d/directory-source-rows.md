### Changed
- **Directory sources no longer destroy each other, and an admin edit survives every import.** Each
  source keeps its own rows, and every field of a person is decided on its own: an admin edit, then
  the first source in the source order that speaks for the field, then directory sync. A source
  speaks for the columns its file has, so a file with only `email` and `title` changes only titles,
  and an empty cell in a column it has clears the field. Removing a source or importing a snapshot
  that leaves someone out keeps the person while another source, sync or an admin edit holds them.
  A new source goes last in the order; `agnes admin directory sources --order hr,lms`,
  `PATCH /api/admin/directory/sources/{source}` and `admin_directory_source_rank` reorder them.
  Admin edits are set with `agnes admin directory person set`, `PATCH /api/admin/directory/people/{person}`
  and `admin_directory_person_set`, released with `person release`, and
  `agnes admin directory differences` lists the edits that differ from the sources. Source row counts
  no longer include admin edits.

### Fixed
- **A rollback and a new upgrade leave the directory as the sources say.** The upgrade re-derives the visible
  row of every person it restores from the stash, so a change made while the database was rolled back no
  longer outlives the next upgrade, and it recounts every source's rows and matched accounts. `agnes admin
  directory person set` and `release` name the source of each field, so an admin edit reads as `admin`.
