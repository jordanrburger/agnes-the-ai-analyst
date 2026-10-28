### Fixed
- **A Store submission says which check blocked it and what to do.** A `blocked_llm` verdict records
  `blocked_by` (`security`, `size`, `content_quality`) and what of the bundle the review read; the status
  endpoint, `agnes store status`, the MCP `store_status` tool and the item page show the gate with a hint
  for each. A bundle blocked only because it is too large to read in full is shown as waiting for an admin,
  never as a security block, and the upload wizard lets it through to the admin queue. A real `high`
  finding still blocks on security. See `docs/STORE_GUARDRAILS.md`.
- **A large plugin can pass the Store review, and description hints converge**, behind the rollout switch
  `store_review_gates` (off by default). On, the review reads up to 256 KB of a bundle instead of 50 KB, no
  longer tells the model to rate an over-budget bundle medium, and marks findings that are only about
  unseen content; a description that follows a rewrite an earlier review of the same item suggested passes
  the content-quality check.
