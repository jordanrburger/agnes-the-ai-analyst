### Added
- **Claude Enterprise usage in the catalog (off by default).** In `/admin/data-sources`, **Add source**
  now offers Claude Enterprise: an admin pastes an Analytics API key (stored in the vault and tested
  on save), and one last step registers `claude_enterprise_usage_daily` (tokens per day, person,
  product and model) and `claude_enterprise_engagement_daily` (per-person activity counts), puts
  them in a data package with a row rule so each person reads only their own rows and admins read
  all, and starts the first sync. The first pull reads the last 30 days; after that the tables sync
  daily at 05:00 UTC and recent days are re-read because Anthropic revises them. Turn it on with
  **Claude Enterprise usage sync** in `/admin/server-config`. See the admin guide for Claude
  Enterprise usage in the documentation.
