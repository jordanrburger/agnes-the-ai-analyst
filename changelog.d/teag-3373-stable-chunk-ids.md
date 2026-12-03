### Changed
- **A Collection chunk keeps its id when its file is ingested again and the
  chunk's section and text did not change.** Until now every re-ingest gave
  every chunk a new random id. Existing chunks change id once, at their next
  ingest. Each local knowledge package is rebuilt once after the upgrade, so
  the next `agnes pull` downloads it again.
