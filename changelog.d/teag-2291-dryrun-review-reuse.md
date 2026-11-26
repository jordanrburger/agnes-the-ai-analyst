### Fixed
- **Checking a Library upload before submitting no longer pays for a new AI
  review every time.** A dry-run of a bundle reviewed in the last 15 minutes
  reuses that verdict, and each user can start 30 new dry-run reviews per hour
  (`guardrails.dryrun_reviews_per_hour` in `/admin/server-config`, `0` turns
  the cap off). Over the cap the upload goes ahead and gets the regular
  review. A real upload is still reviewed on its own.
