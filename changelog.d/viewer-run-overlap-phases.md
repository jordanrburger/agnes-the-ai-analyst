### Changed
- **Reports with both plain SQL entries and certified-query entries refresh
  faster for each reader.** The certified entries of a reader's refresh now
  start at the same time as its plain SQL entries instead of after them; both
  still share the reader's live-data query slots, and results are stored as
  before.
