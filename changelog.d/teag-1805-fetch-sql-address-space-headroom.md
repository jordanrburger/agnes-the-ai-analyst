### Internal
- **The isolated SQL runner no longer crashes on hosts with many CPUs.** Its
  address-space limit is now headroom above what the process already uses after
  loading the SQL engine, whose footprint grows with the CPU count and thread stack
  size, instead of a fixed ceiling that such hosts exceeded before the first query.
  `mq_triage` also reports a failed job whose log is gone instead of crashing.
