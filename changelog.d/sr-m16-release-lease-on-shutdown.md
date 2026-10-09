### Fixed

- SR-M16: A chat server that pauses its sessions on shutdown now releases their routing leases, so a Slack message arriving right after a restart is no longer forwarded to a stream nobody reads and silently left unanswered.
