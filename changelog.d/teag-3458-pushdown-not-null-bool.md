### Fixed
- **Team-wide telemetry questions over `agnes_telemetry_everyone` now run instead of hitting the row limit.** A
  query over a built-in table now also narrows what it copies through `IS NOT NULL` on a text, time or boolean
  column and a true/false test of a boolean column (`WHERE is_error`, `NOT is_error`, `is_error = TRUE`), and a
  window such as `occurred_at >= now() - INTERVAL 1 DAY` on a time-zone-aware column copies that day instead of
  three. A week of top skills, a week of errors and a one-day window now answer on a busy instance; a week with no
  other filter is still refused with the same message.
