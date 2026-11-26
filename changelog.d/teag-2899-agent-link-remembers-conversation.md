### Changed
- **Reopening an agent's link loads its conversation sooner.** The browser remembers which conversation belongs to each
  of your agents (only the conversation's identifier, per person, in the browser's local storage), so a link to an agent
  asks for that conversation's messages straight away and starts loading the conversation view at the same time. If the
  remembered conversation is no longer the agent's, the right one is loaded as before.
