### Added
- **Every absence is one query away: the `agnes_absences` table.** Directory absences are now a read-only table in the
  new seeded data package **Agnes People** (`agnes-people`), read live from the directory on each query, with the
  person's email and name, the first and last day and the half-day flags. It leaves out the people the People page
  leaves out and is empty while People is switched off. Grant the package to the groups that may see People; a
  workflow agent step then reads a whole date range with `query_tables`, for example to fill a shared calendar.
