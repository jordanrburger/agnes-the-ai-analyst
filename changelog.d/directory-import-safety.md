### Changed
- **A directory import that names nobody is refused.** `PUT /api/admin/directory/sources/{source}` and
  `agnes admin directory import` answer `409 directory_import_empty` instead of silently removing everyone
  the source held, the same rule the web import already followed. An import now answers how many people it
  added, kept and removed, and which ones left.

### Added
- **Preview an import and remove a source.** `agnes admin directory import --dry-run` (`dry_run` on the
  import call) shows who would be added and removed and writes nothing. `DELETE
  /api/admin/directory/sources/{source}` and `agnes admin directory remove-source` remove an imported source
  and the people it holds. `agnes admin directory sources` lists every source in its precedence, including
  Admin edits and the directory sync of each identity provider.
