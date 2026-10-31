### Fixed
- **`agnes admin config apply --dry-run` now shows only what the apply changes.** A key left out of a
  partial file was listed as cleared (`True -> None`), while the apply kept it. The dry run now previews
  the same merge the server writes: a key left out keeps its value, and a key set to `null` is shown
  as removed.
