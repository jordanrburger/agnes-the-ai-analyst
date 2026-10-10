### Fixed
- **`agnes chat --once` and piped `agnes chat <slug>` no longer delete the
  session when the connection drops mid-turn.** A lost connection, a stream
  that ends without a terminal event, or a stream-only idle timeout used to
  trigger the same cleanup as a finished turn, which stopped a turn that was
  still running on the server and discarded its reply. The session is now kept
  and the error on stderr names it: "Turn completion could not be confirmed for
  session `<id>`. It may still be running. Check saved output with
  `agnes chat transcript <id>` before resubmitting.", saying whether the CLI
  could not connect or the stream was interrupted, and where the full
  traceback is. `--json` keeps its event list on stdout and now prints this
  diagnostic on stderr. A finished turn, Ctrl-C, empty input and a rejected
  request still free the session immediately; a kept session is reclaimed by
  the server's idle reaper. Exit codes are unchanged.
