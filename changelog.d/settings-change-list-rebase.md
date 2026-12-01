### Fixed
- **A proposed connection, plugin or knowledge change still applies after another one was added.** When the agent
  showed several cards at once and you connected one service on the first card, the card that proposed adding another
  connection answered "Changed since this was proposed. Ask the agent again." Applying it now adds or removes only what
  it proposed and keeps what changed meanwhile, and Undo of such a change takes back only its own items, unless that
  change was the one that first limited the agent to chosen items.
