### Added
- **A per-reader live-data report can open with one request.** With the
  rollout switch `artifact_live_direct` on, the page asks for all its numbers
  in one request and each number appears as soon as its query finishes,
  instead of one read per number, a refresh and repeated progress checks. The
  queries run as the reader with the same access rules and limits as a
  refresh, take the same per-reader query slots, and nothing is kept on the
  server. Each reader has their own daily limit of such opens, so one reader
  can no longer use up the report's refreshes for everyone. Check numbers is
  hidden on reports that open this way.
