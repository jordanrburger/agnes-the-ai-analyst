### Changed
- **With fact extraction on, every Collection is read into the knowledge graph by
  itself.** Every 10 minutes a run is queued for each Collection with new or
  changed documents, including everything already there when the upgrade lands,
  within the daily spend cap. Collections fed by SharePoint keep being read after
  their crawl, and managed document Collections are left out.

### Fixed
- **Pruning folders excluded from the graph no longer leaves those documents
  recorded as extracted**, so they are read again if the exclusion is lifted.
