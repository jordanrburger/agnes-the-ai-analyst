### Changed
- **The `corporate-memory-recheck` scheduler row now appears only while `corporate_memory_v2.enabled` is on**, like `corporate-memory-check`. Instances with memory off no longer enqueue an hourly job that only reports `skipped`. Turning memory on still needs no restart, because the scheduler re-derives its rows every minute.
