### Fixed
- **Admin setup progress no longer counts what Agnes ships for itself.** The
  `/admin` setup chain and the rail's Finish setup count ignore Agnes's own
  usage tables and its built-in usage package, so a fresh install no longer
  starts with "Choose the tables" and "Group tables into packages" ticked, and
  sharing that package no longer ticks "Share packages with groups". The
  rail's setup list now names the steps the way `/admin` does. Instance
  settings' "Needs attention" line says how many settings are left to set up
  ("3 to set up") instead of "setup 1 of 6 done", so it no longer reads like a
  second count of the `/admin` chain.
