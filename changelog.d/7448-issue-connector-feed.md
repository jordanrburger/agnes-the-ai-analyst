### Added
- **Issue Connectors read what happens to their reports and open threads for reports filed in Agnes.** With the
  `issue_connectors` switch on, `GET /api/issue-connector/v1/feed` returns a connector's new comments, status changes
  and responder changes for the reports linked to its threads, from an opaque cursor, at least once; `POST
  /api/issue-connector/v1/acks` records what it posted, so its own posts are never sent back as new messages; `GET
  /api/issue-connector/v1/links` is how it catches up after its cursor expires (an admin resync, or 7 days). A
  connector with `--opens-threads` is asked to open a thread for each report filed in Agnes. Nothing about a report
  filed from a page that needs a right reaches a connector. `agnes admin issue connector show` lists its unacked
  events (#7448).
