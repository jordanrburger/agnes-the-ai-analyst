### Fixed
- **The CLI names the real problem when no server is configured or the network fails.**
  A profile with no saved server now says "No agnes server is configured for this
  profile" with the `agnes init` / `agnes auth login` command to run, instead of
  advising a VPN or firewall check against `localhost`. A connection, timeout or
  protocol failure in commands such as `agnes chat sessions` and `agnes library`
  now prints the same one-line connection message as the rest of the CLI, with the
  real timeout, instead of `internal CLI error (ConnectError)`.
- **An empty `AGNES_CONFIG_DIR` uses the default `~/.config/agnes/`.** It used to
  mean the current directory, so error logs and update caches appeared wherever
  the command ran. An explicit `.` or relative path is still honoured.
- **`agnes artifact read --limit` accepts 1 to 200000 and says so in `--help`.**
  A value outside that range is refused before any request, instead of an
  unformatted server validation error.
- **`agnes agent ask` reports the whole `--timeout` it was given when the wait runs
  out** ("Wait budget exhausted (--timeout=150s)"), instead of the few seconds left
  after the synchronous request, such as "Timed out after 1s".
