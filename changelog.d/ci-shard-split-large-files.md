### Internal
- CI sharding now cuts a test file heavier than a quarter of a shard's load into chunks (`<path>#<k>/<n>` in the shard list) that are packed independently, so one slow file no longer sets a shard's wall-clock. A test missing from `.test_durations` is placed by a stable hash of its node id, so every test still runs in exactly one shard.
