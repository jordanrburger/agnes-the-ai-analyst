### Fixed
- **An artifact page with live data shows its numbers sooner after a refresh.** The page used to read
  the same query result several times: every panel waiting on a first-time refresh sent its own read
  afterwards, and the viewer's sync after a refresh made every panel read its rows a second time even
  when the page already had them. Concurrent reads of one query now share one request, and when that
  sync brings no data change the panels keep their rows and only a panel whose last read failed reads again.
