### Internal
- **The issue rules and the label allowlist now live in the repo.**
  `.github/backlog/rules.yml` holds the 32 issue rules (13 common, per-kind
  rules and readiness levels R0-R3) and `.github/backlog/labels.yml` the
  labels an issue may carry: ten `area:*` labels, `ready:r0`..`ready:r3`,
  `needs-shaping` and the existing labels still in use. A test checks that
  both files parse and every rule and label is well formed.
