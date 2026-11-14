### Added
- **Issue Connectors file reports and add comments on behalf of the people in a thread.** With the
  `issue_connectors` switch on, a connector calls `POST /api/issue-connector/v1/reports` to file a report from a new
  thread and `POST /api/issue-connector/v1/comments` to add a thread message; both are idempotent on the thread and
  message ids. A poster whose email domain is on the connector's list and who matches a user here posts as that user;
  anyone else posts as an external reporter, whose report reaches the support tracker with no email. Each connector
  has a filing and a comment cap a minute; going over the filing cap again within ten minutes pauses its filing and
  tells every admin. The issue queue, the report drawer and `agnes issue show` say "via" and the connector's name
  (#7448).
