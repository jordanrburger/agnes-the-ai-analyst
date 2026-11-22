### Fixed
- **Checking a followed number works when its report's data has gone stale.** A
  check now reruns the queries of each shared-data report it reads before
  judging the numbers, once the saved data is past half its freshness limit,
  within the report's own refresh interval and daily cap. Before, it only
  reread the saved snapshot, so a report nobody had opened for two days made
  every check fail with no current values.
