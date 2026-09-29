### Fixed
- **Fixed a brief window where two replicas could both act as the leader** for
  a singleton consumer (Slack Socket Mode, the Telegram poller, or the
  paused-sandbox reaper) during a coordination-backend partition. The
  lease-holding replica now stops itself based on how long it has been since
  its *last successful* renew, rather than since its first failed one, so it
  always lets go before its lease can have expired and been picked up by
  another replica.
