### Fixed
- **Chat and agent conversations reconnect on their own.** A dropped connection, a
  server restart, a runner that comes back slowly or a conversation that cannot
  start while nobody is sending no longer ends in a red "reload the page" banner, and the "This answer may
  still be running" and "Cannot confirm whether this answer is still running"
  lines are gone too.
  The conversation keeps reconnecting quietly in the background and right away
  when you come back to the tab or your network returns. A message you send
  while the connection is down waits and goes out by itself once it is back,
  and the message box stays usable meanwhile; only when the server answers but
  the agent cannot be started for two minutes is it marked as not sent, with Retry.
  A message that was still waiting when you reloaded or closed the tab goes out by
  itself the next time you open the conversation, and a question that gets no
  answer for two minutes shows one quiet "Still waiting for the agent" line. Only a conversation that is really
  gone or no longer yours says so.
