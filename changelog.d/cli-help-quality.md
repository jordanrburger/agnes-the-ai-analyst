### Changed
- **`agnes agent --help` and `agnes artifact --help` are grouped into sections
  with one-line summaries.** Commands are listed under headings such as
  "Runs & results" or "Sharing & access", and each summary is a short sentence
  in plain language; caveats, flags and API details moved to the command's own
  `--help`.

### Internal
- CLI help text now has rules (one-line summary of at most 80 characters,
  no API paths or internal words, sections for groups past 12 subcommands),
  checked across the whole command tree by `scripts/cli_help_lint.py` and
  `tests/test_cli_help_panels.py`. Existing violations are frozen in
  `tests/snapshots/cli_help_violations.txt`, a list that only shrinks.
