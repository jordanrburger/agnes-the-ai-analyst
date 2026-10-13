### Added
- A report's trusted numbers page now says why a number is not verified and what to do next, and offers **Request certification**, which opens a short form in the app with the report already filled in. The reader confirms what should be certified, suggestions are shown first, and a duplicate request becomes a vote that keeps the report as an occurrence.
- `GET /api/certification-requests/prefill` resolves the hints a report link carries for the signed-in reader.

### Changed
- A filter card that cannot apply now says whether the metric owner switched the filter off, the number does not support that dimension, or the report does not offer it; the reader manifest carries `reader_filter_reasons` and `reader_time_range_reason`.
- Report components keep cards, tables and charts inside their container, never break a number mid-value, and the report starter lays its key numbers out in a responsive grid.

### Fixed
- The numbers page uses the instance's brand instead of a fixed product name.
