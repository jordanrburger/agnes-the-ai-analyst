### Fixed
- **A native agent run that survives a sandbox crash no longer forgets what it
  did before the crash.** The crashed sandbox's tool calls are saved in the
  run's transcript as an interrupted message, and the restarted runner is told
  which tool calls already ran, so it continues the work instead of starting
  it again. The run record counts the restarts in `end_detail.sandbox_restarts`,
  and the server log names each crash with the runner's exit code and the
  container's state (`absent` when something outside the gateway removed it).
