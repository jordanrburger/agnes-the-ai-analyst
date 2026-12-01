### Added
- **A report parameter can require a month written YYYY-MM.** A `string` or `string[]` parameter of an
  artifact's live-data query, or of a certified query, may declare `"format": "year_month"`. Its default,
  allowed values and every value a reader sends must be a year and month with the month 01 to 12, such as
  `2026-01`; `2026-13`, `2026-1` and `26-01` are refused with `invalid_parameter_value`, and
  `<agnes-filter>` shows the same message before sending. Any other format name is refused at publish with
  the list of accepted formats; custom patterns are not supported.
