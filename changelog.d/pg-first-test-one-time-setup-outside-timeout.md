### Internal
- The one-time Postgres test setup on each test worker (importing the app,
  building the migrated template database and the shared app) no longer
  counts against the first test's 60-second timeout, so that test stops
  timing out on a busy runner. Each test still has the full limit for its
  own work.
