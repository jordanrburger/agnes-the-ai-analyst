### Fixed
- **When an MCP source refuses an agent's own credential, the error now says so.**
  It used to read "your sign-in for this source was rejected ... Reconnect it"
  (or, for Slack, "Reconnect Slack"), which could not help: the agent sends its
  own credential instead of the usual sign-in, also on a source switched to
  OAuth after the agent's credential was stored. The message now names the
  agent's credential and the command its owner runs to remove or replace it
  (`agnes agent credential remove <agent> --mcp-source <source id>`), and live
  data views no longer offer to reconnect for it. See
  [Troubleshooting](/documentation/troubleshooting).
