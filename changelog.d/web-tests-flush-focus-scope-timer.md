### Internal
- The web unit tests wait one tick after each test's cleanup, so the timer a
  closing dialog's focus trap queues runs while that test's page still exists.
  When it fired after the file finished it raised an unhandled `dispatchEvent`
  error that failed a shard whose tests had all passed.
