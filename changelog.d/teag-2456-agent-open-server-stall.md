### Fixed
- **Opening an agent is faster and no longer holds up the server.** The agent detail and its
  "works with" summary used to run on the server's event loop and check every tool of every
  connection with its own database reads, so opening an agent with many connected tools took
  seconds and stalled every other request meanwhile. Both now run off the event loop, the tool
  check reads grants, write permissions and sign-ins once per request instead of once per tool
  (about seven times fewer database reads), and the result of checking which tools the agent's
  sandbox can load is reused while those tools stay the same. The Agents page now fetches an
  agent's detail and its reach once when you open it, where it fetched each twice before (and
  the detail three times in the agent builder).
