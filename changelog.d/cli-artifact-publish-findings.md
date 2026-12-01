### Fixed
- **`agnes artifact create` and `update` now say why a publish was refused.**
  When the server lists findings (for example a query over the parameter
  limit), each one prints as `name: reason` under the error, and `--json`
  prints the whole refusal as a JSON object instead of a plain-text line.
- **`agnes artifact update ID --base-version N --queries FILE` works on its
  own.** Changing only the queries or report actions no longer needs the page:
  the CLI sends the page of version N again with its title, summary and
  keywords (unless you pass new ones), and the latest-version check still
  applies. A version published from parts still needs `--parts`.
