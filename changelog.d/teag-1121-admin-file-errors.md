### Fixed
- **`agnes admin news edit --from` names the file problem** instead of `internal CLI error`: a
  missing file says `Path not found: <file>`, a directory or unreadable file says
  `Error: cannot read <file>: <reason>` (exit 1), and a file that is not YAML or JSON, or holds
  neither an `intro` nor a `content` key, is refused as an invalid value (exit 2) without
  touching the draft.
- **Other `agnes admin` commands that read a local file answer the same way**: `grant batch`
  for a missing file or a directory; `metadata-apply` and `directory import` for a file that is
  not valid JSON (and `metadata-apply` for one without a `tables` object); `register-table`,
  `update-table`, `table-policy preview`, `jobs enqueue`, `digest create` and `digest edit`, `semantic import` and
  `semantic source add --kind upload` for a directory given as the file.
