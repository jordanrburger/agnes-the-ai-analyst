### Fixed

- `agnes init`'s unattended run no longer points its reader at a command that
  reader cannot run. The branch exists because an agent is relaying the
  install, and it said the machine-wide settings write "is not done
  unattended" and then offered, as the alternative, re-running a command that
  performs exactly that write — so the agent relayed it, the operator approved
  it, and nothing could happen. The command is still named; the message now
  says a person runs it at a shell prompt rather than approving it for an
  agent, and that auto mode may refuse it on their behalf anyway.
