### Fixed
- **A paused conversation on a Computer no longer keeps working in the
  background.** Pausing stopped only the conversation's runner, while its
  agent runtime kept running and using CPU on the Computer. Pausing and
  resuming now stop and continue every process the conversation started, the
  way a docker sandbox is paused as a whole.
