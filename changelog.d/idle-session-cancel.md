### Fixed
- **Cancelling an idle session through the agent API no longer adds empty assistant messages.**
  The endpoint still returns HTTP 202 and cancels an active turn as before.
