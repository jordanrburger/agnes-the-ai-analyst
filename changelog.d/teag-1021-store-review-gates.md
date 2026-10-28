### Fixed
- **A large or noisy Store submission no longer fails the AI review for the wrong reason**, behind the
  rollout switch `store_review_gates` (off by default). On, the review reads up to 256 KB of a bundle
  instead of 50 KB and is no longer told to rate an over-budget bundle medium; a bundle it could not read in
  full waits for an admin instead of reading as a security block; a security block from the first model
  stands only if a second review on the next tier (Haiku to Sonnet to Opus) agrees; a byte-identical
  resubmission reuses the earlier verdict; and a description that follows a rewrite an earlier review of the
  same item suggested passes the content-quality check. The submitter sees which gate blocked (security,
  size, content quality) and what to do in `agnes store status`, the MCP `store_status` tool, the status
  endpoint and the item page. See `docs/STORE_GUARDRAILS.md`.
