### Changed
- **A conversation on a computer no longer moves to a temporary sandbox when the computer cannot start.**
  It always runs on the person's computer. A host that cannot be reached is retried a few times; if the
  computer still cannot start, the message is not answered and the chat says why and what to do, instead of
  quietly running without the computer's files. Admins see a `computer.start_failed` audit row with the reason.
