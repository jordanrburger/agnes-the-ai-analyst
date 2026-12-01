### Added
- **A report parameter can require a month written YYYY-MM.** A `string` or `string[]` parameter of an
  artifact's live-data query, or a `string` parameter of a certified query, may declare
  `"format": "year_month"`. Its default, allowed values and every value a reader sends must be a year and
  month with the month 01 to 12, such as `2026-01`. Publishing an artifact whose declaration or default does
  not fit is refused with `422 invalid_queries`, the reason in its findings, and any other format name is
  refused with the list of accepted formats. A run with a value such as `2026-13`, `2026-1` or `26-01` is
  refused with `invalid_parameter_value`, and `<agnes-filter>` shows the same message before sending.
  Custom patterns are not supported.
