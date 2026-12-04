### Changed
- **With fact extraction on, shared Collections are read into the knowledge graph
  by themselves.** Every 10 minutes runs are queued for Collections shared with a
  group that have new or changed documents, none while two such runs wait or
  run, including everything already there when the upgrade lands. The daily
  spend cap stops new work. Submitted batches are not reserved against it, so a
  day can end above the cap, normally by no more than two runs' document limit;
  a worker restart can add to that, and an unlimited document limit removes the
  bound.
  Collections fed by SharePoint keep being read after their crawl; private and
  managed document Collections are not read by themselves.

### Fixed
- **Pruning folders excluded from the graph no longer leaves those documents
  recorded as extracted**, so they are read again if the exclusion is lifted.
- **The record of what was extracted from a Collection without a SharePoint
  connection is no longer deleted every few minutes** on instances with managed
  SharePoint access, which made each run read the whole Collection again.
