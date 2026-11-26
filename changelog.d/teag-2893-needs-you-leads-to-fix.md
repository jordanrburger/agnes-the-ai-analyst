### Fixed
- An agent that needs you now shows what it needs, with the fix, at the top of
  its conversation, on a phone too. Before, the conversation page only said
  "Needs you". In the agent panel's schedule list, a run waiting for a tool
  approval now reads "Needs you" with "Allow the tool" or "See why".
- A personal sign-in that a service rejected (for example Gmail after Google
  revoked it) now reads as expired, with one "Sign in again" link, on the
  connection page, the agent's schedules and in chat. Before, the connection
  still said "Connected" and the agent pointed at different reconnect pages.
  An access token that is merely stale is refreshed on the next call instead.
- Undo after "Allow tool" in the Inbox puts the run back in Needs you. Fixing
  one schedule of an agent keeps its Inbox row while its other schedules still
  need you.
