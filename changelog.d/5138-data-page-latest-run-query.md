### Fixed
- **The admin Data page loads in seconds again on instances with a long
  SharePoint crawl history.** Finding each connection's latest crawl run read
  the report of every past run, so the page and the fleet view
  (`/api/admin/sharepoint/extraction/runs?all=1`) took 20–35 s and got slower
  with every crawl; the query now reads only the newest run per connection.
  `GET /api/admin/source-pipelines` also no longer blocks other requests
  while it runs.
