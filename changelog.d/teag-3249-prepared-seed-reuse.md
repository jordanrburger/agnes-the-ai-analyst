### Fixed
- **Kept numbers show at once even when a page reads the same query in two
  places**, for example a chart and its provenance note. Before, the second
  reader waited for the full refresh; now every reader of that query gets the
  kept numbers until fresh ones arrive, a refusal drops them or their 72-hour
  lifetime ends, after which the page asks for live data again.
