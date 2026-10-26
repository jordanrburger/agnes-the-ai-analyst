### Fixed
- **CLI help no longer drops text in square brackets.** `agnes collections edit --help`
  shows the slug characters `[a-z0-9-]` again, `agnes query --help` and
  `agnes explore --help` show `--scope`'s default `[default: auto]`,
  `agnes semantic-model context --help` the `[model]` label, `agnes agent trigger create --help`
  the `[value]` of `--when`, and `agnes admin sessions search --help` the `[scope]` note.
  `scripts/cli_help_lint.py` now reports help text that the help screen would read as markup.
