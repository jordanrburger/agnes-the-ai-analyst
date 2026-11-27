### Fixed
- **A per-reader report refreshes once, however often you press Refresh data.**
  While a refresh is running, *Refresh data* in the document menu says
  *Refreshing data…* and stays off, also when the page started the refresh
  itself. A second refresh of the same report by the same reader -- another
  tab, a reload -- waits for the running one and shows its numbers instead
  of running every query again and slowing every other reader.
