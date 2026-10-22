### Fixed

- **`agnes update` now says why its `global` step failed.** The `update.log` entry carries each
  failing row's detail instead of a bare `plugins=error; mcp=error`: the plugins and client adapter
  rows name the exception type and write its traceback to `last-error.log`, and the `mcp` and
  `mcp_server` rows give the `claude mcp get` exit code and the end of its stderr (or the timeout).
  `agnes global status` and `agnes global disable` show the same failure. `agnes doctor` now lists
  the Claude Code global rows when the global layer is enabled, and reports a client whose status
  takes longer than 90 seconds as `unknown` instead of hanging. A `claude plugin list` that never
  answers now gives up after 120 seconds instead of blocking the step.
