### Removed
- **The chat co-drive strip no longer draws an Invite or Fork button that does
  nothing.** The button had no click handler, and the owner's Invite would
  have appeared inside a co-session, while inviting actually forks the owner's
  personal session into a new one. The co-drive web surface is still
  unfinished beyond this button: no page renders the strip's host element and
  the server does not yet send the participant roster. Inviting and forking
  remain available through `POST /api/chat/{session_id}/invite` and
  `POST /api/chat/{session_id}/fork`.
