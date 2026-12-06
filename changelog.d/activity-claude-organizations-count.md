### Added
- **The Activity center counts the different Claude organizations behind your
  sessions.** The Claude account card shows **Different Claude organizations**:
  how many different Claude organizations your Claude Code sessions reported in
  the period, so a token total can be read next to the subscriptions that
  produced it. An admin can show the same number for each person on the
  leaderboard with the new switch `instance.activity_leaderboard_organizations`
  (off by default). The organization ids are never shown, and sessions from
  before the instance recorded organizations are not backfilled. Postgres
  only.
