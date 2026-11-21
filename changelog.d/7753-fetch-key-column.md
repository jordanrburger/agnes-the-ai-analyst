### Added
- **An artifact fetch can now read a tool answer keyed by name, one entry per row.** Many tools return
  a series or a breakdown as an object keyed by month, region or product instead of a list, which
  failed with `fetch_not_tabular`. A fetch spec may now set `key_column`: `rows_path` then points at
  that object, every entry becomes one row, the entry key lands in that `VARCHAR` column first in
  the table, and column paths are read inside the entry value. Fetches without `key_column` behave
  exactly as before. Column and other path fields also accept keys with inner spaces, such as
  `movements.Net New.accounts`.
