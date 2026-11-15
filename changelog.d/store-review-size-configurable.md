### Added
- **Admins can raise how much of a large Store upload the AI review reads.**
  New `guardrails.review_max_bytes`, `guardrails.review_per_file_max_bytes`
  and `guardrails.review_max_file_bytes` in `/admin/server-config` replace
  the hardcoded 256 KiB / 64 KiB / 256 KiB large-path limits, read on every
  review. Defaults are unchanged; the total is capped by the routed review
  models' context windows. An unchanged resubmission no longer reuses a verdict that could not read the
  whole bundle, so it is reviewed again under the new limits. The large path
  now counts UTF-8 bytes instead of characters, so non-ASCII text uses more of
  the budget. The settings apply only with `store_review_gates` on, the
  existing rollout switch. See `docs/STORE_GUARDRAILS.md`.
