### Fixed
- **An idle chat no longer reports "could not finish that answer" when its sandbox stops.** A
  sandbox that stopped while no answer was running, for example during a server update, showed
  that error with Details `subprocess_crashed` even though nothing had been asked. The error now
  appears only when an answer was actually running.
