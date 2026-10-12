### Changed
- **Turning on `corporate_memory_v2.enabled` no longer needs a scheduler restart for memory checks.** The `corporate-memory-check` row is now registered on every Postgres instance, like `corporate-memory-recheck`. The job reads the switch on each run and reports `skipped` while memory is off.
