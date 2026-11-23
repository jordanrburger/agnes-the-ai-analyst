### Changed
- **A person's agents share one computer.** An agent with no computer assigned
  works on its owner's "My computer", created the first time one of them needs
  it, instead of getting a computer of its own on its first run. An agent gets
  its own only when its owner asks (**+ New computer for this agent**,
  `agnes agent computer assign <agent> --own`, or a chat request). Agents that
  already have their own computer keep it.
- **A person may have one computer by default.** `computers.max_per_owner`
  now defaults to 1 (was 10). A new computer or an agent's own computer beyond
  it is refused with "You have reached your limit of 1 computer. An admin can
  raise it."; people who already have more keep them all.
- **The instance-wide running cap is off by default.** `computers.max_running`
  now defaults to 0 (no cap; was 5) and stays as a host-safety cap an operator
  can set.

### Fixed
- **A conversation that cannot use its computer says why in the chat.** When
  a computer cannot start (the server's running cap, an unreachable host, a
  computer that did not get ready, a failed start), the chat shows a warning
  with the reason and the next step, and the agent is told the person saw it.
- **"Starting your computer…" shows only while the turn really waits for the
  computer**, driven by the server, and no longer stays on every turn after a
  conversation fell back to a temporary sandbox.
- **`agnes pull`, `agnes push` and `agnes init` in a chat sandbox** say they
  are not used there and that data is served live (`agnes catalog`,
  `agnes query`), instead of asking for a token.
