### Fixed
- **`agnes admin config apply --dry-run` no longer lists keys left out of a partial file as cleared.** It
  showed such a key as `True -> None`, while the apply kept it. The dry run now previews the same merge the
  server applies: a key left out keeps its value, a key set to `null` is shown as removed, and a stored
  value the export leaves out (a credential, a `connectors` literal) shows as `<not exported>`.
