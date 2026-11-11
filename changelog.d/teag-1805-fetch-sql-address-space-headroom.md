### Internal
- **The isolated SQL runner's memory cap no longer depends on the host's CPU count.**
  Its address-space limit is now headroom above what the process already uses after
  loading the SQL engine, instead of a fixed ceiling that hosts with many CPUs and a
  large thread stack size exceeded before the first query. `mq_triage` also reports a
  failed job whose log is gone instead of crashing.
