### Changed
- **A conversation whose plugins changed while it was paused continues on its agent's computer.**
  Before, a conversation whose computer's plugins could not be refreshed, or one that had run in a
  sandbox while its agent now has a computer, was moved to a temporary sandbox for good. Now Agnes
  refreshes the computer's plugins and continues the conversation there; if that cannot be confirmed,
  the message is not answered and the chat says why, so it can be sent again.
