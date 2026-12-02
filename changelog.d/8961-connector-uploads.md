### Added
- **An Issue Connector can attach files.** `POST /api/issue-connector/v1/comments/{comment_id}/uploads`
  attaches a file to a comment the connector added, with the caps and delivery of a comment upload in the web
  app, and `PUT /api/issue-connector/v1/reports/{report_id}/screenshot` attaches the screenshot of a report it
  filed. `POST /comments` takes `attachment_count` and `POST /reports` takes `expect_screenshot`, so the comment
  or report waits for its files before it goes on to the support tracker.
