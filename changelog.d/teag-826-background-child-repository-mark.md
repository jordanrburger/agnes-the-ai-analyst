### Fixed
- **An agent token can no longer read a background run started from a conversation that read your Personal
  Knowledge Repository.** The background run's conversation now keeps the repository mark of the conversation
  that started it, so the agent's token is refused there and on the run's transcript, as it already was on the
  starting conversation. Agent tokens are also refused on any repository-marked conversation, private or not.
