### Changed
- **A connector that opens threads gets what the new-issue card shows.** A
  `thread.requested` event, and its entry in `thread_requests` on `/links`, now
  carries the report's page, app version and commit, chat session, the admin
  link and the screenshot link, each only when the card would show it. Like
  the card, it waits up to 20 seconds for a screenshot that is still uploading,
  and the connector's answer request for that report waits with it.
- **An automated answer on a report's page is badged "Automated"** instead of
  "Admin".
