### Fixed
- **Chat uploads now reach the sandbox on an engine-backed instance.** With
  `chat.provider: kai-agent`, a file attached in chat uploaded fine and the
  composer named it as `uploads/<name>`, but nothing carried the directory
  into the sandbox — so the agent correctly reported that the path did not
  exist and read as if it were denying its own attachments (#2589). The
  caller's `uploads/` now rides both channels that fill an engine sandbox: the
  per-session workspace tarball (`GET /api/kai/workspace`), which the engine
  fetches whenever it starts a fresh agent process, and the turn's own file
  parts, which reach a sandbox that is already running — the only route for a
  file pasted mid-conversation. Each channel is budgeted for its own limit,
  and an attachment that fits neither is now named in the turn instead of
  silently missing, so the agent says so rather than being blamed for it.
  Co-drive sessions deliver no uploads, matching the docker provider.
