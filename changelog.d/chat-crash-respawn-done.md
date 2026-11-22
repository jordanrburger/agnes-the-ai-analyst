### Fixed
- **A chat turn whose sandbox crashed now ends instead of hanging.** When the
  sandbox running a turn crashed and was restarted, the turn could not be sent
  again, so the web chat, MCP and headless callers waited for an end that never
  came, and the sandbox stayed running and kept its slot until the session's
  time limit. The turn now ends as interrupted and the sandbox can pause as
  usual. The same happens when the restart fails or is given up after three
  crashes. The server log now records the crashed runner's last error and the
  end of its error output, so the cause of a crash can be found.
