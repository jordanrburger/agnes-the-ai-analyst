### Fixed
- **Checking a Library upload before submitting no longer pays for new AI
  reviews every time.** A check of a bundle reviewed in the last 15 minutes
  reuses the security verdict and the skill craft review, and each user can
  start at most 30 new ones of each in any hour
  (`guardrails.dryrun_reviews_per_hour` in `/admin/server-config`, `0` turns
  the cap off). Over the cap the upload goes ahead and gets the regular
  review.
