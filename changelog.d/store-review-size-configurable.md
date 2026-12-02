### Added
- **Admins can raise how much of a Store upload the AI review reads.**
  `guardrails.review_max_bytes` (**Upload review size** in
  `/admin/server-config`, default 256 KiB, live) replaces the fixed budget.
  The review now reads whole files up to it instead of the first 64 KiB of
  each, so a file over 64 KiB no longer holds an upload that fits the budget.
  An unchanged resubmission no longer reuses a verdict that could not read
  the whole bundle, and the budget counts UTF-8 bytes, so non-ASCII text uses
  more of it. See `docs/STORE_GUARDRAILS.md`.
