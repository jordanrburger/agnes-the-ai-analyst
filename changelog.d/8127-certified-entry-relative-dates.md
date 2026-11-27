### Added
- **Certified entries in artifacts take dates that move with the day.** A date
  parameter stored in a certified entry can be `"today"`, `{"days_ago": N}`,
  `{"months_ago": N}`, `{"month_end_ago": N}` or `{"year_start": N}` (negative N
  looks forward), so a dashboard on certified queries shows today's pipeline or
  the last 12 closed months without being published again. The form is stored
  as written and resolved in UTC at every run; the run evidence shows both. A
  result computed for other dates is hidden and refreshed on open. `sql` entries
  accept the same new forms, and `agnes artifact query --param` takes them as
  `name=date:months_ago:12`. Certification and the certified-query run endpoint
  still take literal dates only.
