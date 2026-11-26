### Fixed
- **An artifact page with live data shows its numbers sooner after a refresh.** The page used to read
  the same query result several times: every panel waiting on a first-time refresh sent its own read
  afterwards, and every data announcement (a status check, a sync from the viewer, the screening timer)
  made every panel read its rows again even when nothing had changed. Concurrent reads of one query now
  share one request, and a panel reads its rows again when the data changed, when its last read
  failed, or when its rows are more than a minute old.
