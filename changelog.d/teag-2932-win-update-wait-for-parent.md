### Fixed
- **A Windows CLI update no longer replaces agnes while the command that staged it is still running.** The
  background helper waited on a `tasklist` lookup that counted a failed or slow lookup as "exited" and gave up
  after two minutes, so the install could be moved away under a running `agnes update`, which then failed on
  missing files. It now holds a handle on that process and on the launchers it runs under, checks their start
  time so a reused process ID is not mistaken for them, and keeps the staged update for the next session when they
  are still running after ten minutes or cannot be checked. After a failed install it also runs the restored agnes
  before logging it as restored; a restore that does not run falls back to the cached earlier wheel or asks for a
  reinstall.
