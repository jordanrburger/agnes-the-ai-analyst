### Fixed
- **A crawl with claim extraction on and no ontology saved no longer ends as
  failed.** The extraction pass is skipped, nothing is spent, the source card,
  `GET .../extraction/status` and `agnes admin sharepoint` say "waiting for an
  ontology", and the first saved ontology makes the next pass read the
  documents.
