### Fixed
- **Kept numbers of certified queries over CRM inputs keep their rows.** A
  per-reader report reopened after a restart, or after the morning preparation,
  showed its certified numbers empty while plain queries showed theirs; the kept
  result now holds the rows, and the page counts those numbers as computed. A
  certified number kept before this fix without its rows is computed again on
  the next open; the report's other kept numbers still show at once.
