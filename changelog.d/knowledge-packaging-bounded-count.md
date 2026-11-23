### Fixed
- **Downloadable collection packages stay fresh when one collection is mostly SharePoint content.** Packaging counted every
  chunk of a large collection and then walked all of them to find the few outside SharePoint, which took over half an hour
  and used up the run's time budget before the other collections were rebuilt; on a cold cache the count timed out instead.
  The count now stops at the size limit and reads only the chunks of files outside SharePoint, so each run reaches every
  collection.
