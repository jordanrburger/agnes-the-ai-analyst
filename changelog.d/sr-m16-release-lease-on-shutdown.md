### Fixed

- SR-M16: On a graceful shutdown that pauses chat sessions, the server now releases their routing leases, so a Slack message arriving right after a restart is no longer forwarded to a stream nobody reads and silently left unanswered.
