### Fixed
- **A composed artifact whose design bundle lists its tokens out of alphabetical order keeps its parts when exported
  and imported again.** A publish now compiles the parts in the form they are stored in, so the stored parts
  always recompile to the published page. A version published earlier from such a bundle still imports as a plain
  page, and the import report now lists it under `parts_not_kept` (the CLI prints it) instead of dropping the parts
  silently.
