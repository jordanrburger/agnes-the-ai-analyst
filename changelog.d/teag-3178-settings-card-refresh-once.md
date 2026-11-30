### Fixed
- **Opening an agent's conversation no longer reloads the agent list over and over.**
  Each settings-change card in the history used to refresh the agents, the
  rail and the sessions as it appeared, so a long conversation sent the same
  requests about once a second for its first seconds. A card now refreshes
  them only when its change is applied during a live turn or while the card
  is on screen.
