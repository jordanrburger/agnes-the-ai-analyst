### Fixed
- **`agnes artifact create` and `update` now say why a publish was refused.**
  When the server lists findings (for example a query over the parameter
  limit), each one prints as `name: reason` under the error, and `--json`
  prints the whole refusal as a JSON object instead of a plain-text line.
  `agnes artifact update` without a page now says that the page has to be
  sent again with the new queries.
