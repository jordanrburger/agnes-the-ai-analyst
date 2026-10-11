### Added
- **Admins are told when a SharePoint connection stops being crawled.** A new
  hourly `sharepoint-crawl-watch` job gives every admin a "SharePoint crawl
  overdue" item in the Inbox (Needs you) when a connection has gone more than
  `extraction.crawl_overdue_alert_hours` (default 24, editable in
  `/admin/server-config`) past its scheduled crawl with no crawl completed
  since; the next completed crawl marks it handled. When SharePoint
  connections exist but `extraction.schedule` is empty or invalid, admins get
  one "SharePoint crawls are not scheduled" item instead. Each new alert is
  also posted once to `notifications.alert_webhook_url` when one is set.
  Connections whose own crawl schedule is `off` are never reported.
