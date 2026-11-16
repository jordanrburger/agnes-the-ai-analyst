### Fixed
- **`agnes query` rejects an unknown `--format` and a `--limit` below 1.** A
  misspelled format such as `--format jsno` used to print a table and exit 0,
  and `--limit 0` or `--limit -1` was silently ignored.
  Both now stop with a usage error (exit code 2) before the query runs; the
  formats are `table`, `json` and `csv`.
