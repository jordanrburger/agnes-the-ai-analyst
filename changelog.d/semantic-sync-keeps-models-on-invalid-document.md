### Fixed
- A semantic source sync that meets an invalid document no longer deletes the stored models, so
  their data package links, grants and projections survive until the document is fixed. A Keboola
  Metastore that returns no documents no longer wipes every model either. The sync result and
  `agnes admin semantic source sync` say when nothing was pruned and why (TEAG-839).

### Added
- Admins get a Needs you item in the Inbox when a semantic sync kept its stored models because of an invalid
  document or an empty source; it resolves on the next clean sync.
