### Internal
- **The isolated SQL runner no longer crashes on hosts with many CPUs.** Loading
  the SQL engine started one idle worker thread per CPU; under the runner's memory
  cap those threads crashed the process when they woke up. The runner now stops
  them before applying its limits, and the address-space cap is headroom above
  what the process already uses instead of a fixed ceiling. `mq_triage` also
  reports a failed job whose log is gone instead of crashing.
