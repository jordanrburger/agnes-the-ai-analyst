### Fixed

- **`agnes update` now says why its `global` step failed.** The `update.log` entry carries each
  failing row's detail instead of a bare `plugins=error; mcp=error`: the plugins row names the
  exception type and writes its traceback to `last-error.log`, and the `mcp` and `mcp_server` rows
  give the `claude mcp get` exit code and the end of its stderr (or the timeout). `agnes global
  status` shows the same failure, and `agnes doctor` now lists the Claude Code global rows when the
  global layer is enabled.
