### Fixed
- **`agnes admin list-users` lists up to 10,000 users, not just the newest 1,000.** The plain output ends with
  the number of users listed, and a warning on stderr says when the list reached that maximum. `--json` output
  is still a plain list. `agnes setup verify` counts up to the same maximum and shows `10000+ users` when it
  reaches it.
