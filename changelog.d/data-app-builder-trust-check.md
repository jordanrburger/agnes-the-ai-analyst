### Changed
- **Agents building a hosted data app now know how to add the data check that shows
  Old data and Not ready on the pages with monthly numbers.** The
  `agnes-data-apps-extras` skill describes the `trust` block of
  `agnes-config/views.json`, the read-only action it asks, and the rule to answer
  `last_import: null` rather than `ok` when the app cannot measure an import time.
