### Fixed
- **A telemetry session sent with prompt logging off no longer costs an
  analysis call.** Session analysis treats the placeholder Claude Code
  (`<REDACTED>`) and Codex (`[REDACTED]`) send in place of the text as no
  text.
- **A session attributed only on the client's word feeds no organization
  memory.** A telemetry session whose owner comes from the client's
  `user.email` under a shared token still gets facets, but no memory signal
  is captured from it until a token, an upload, an admin assignment or
  `agnes.user` vouches for the owner.
- **A refused upload can no longer replace someone else's session
  analysis.** An uploaded transcript whose session id the session store holds
  for another person is analysed under its own file key.
