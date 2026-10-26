### Internal
- **Each CI test shard plans its file list in a tenth of a second instead of
  several seconds.** `scripts/ci/shard_files.py` scanned every recorded test
  duration once per test file to find the files worth splitting; it now looks
  up node weights only for the few files large enough to split. The shard
  lists it prints are unchanged.
