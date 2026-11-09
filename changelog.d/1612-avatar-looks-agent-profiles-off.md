### Fixed
- **Pages no longer call the agents API for avatar looks while agent
  profiles are off.** With glass avatars on and agent profiles off, opening an
  avatar the page had no look for (an "agent shared with you" notice for an
  agent no longer shared) fired `GET /api/v1/agents/avatar-looks`, answered
  `403`. Glass avatars now follow agent profiles: while profiles are off, agent
  avatars keep the classic style, and the Inbox's shared-agent panel stops
  checking the agents list too.
