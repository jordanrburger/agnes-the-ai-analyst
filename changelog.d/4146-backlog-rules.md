### Internal
- **The issue rules and the label allowlist now live in the repo.**
  `.github/backlog/rules.yml` holds the 32 issue rules (13 common, per-kind
  rules and readiness levels R0-R3), how an issue's kind is resolved and
  which section headings count as aliases. `.github/backlog/labels.yml`
  lists the labels an issue may carry (ten `area:*` labels with the code
  paths each one covers, `ready:r0`..`ready:r3`, `needs-shaping`, the
  existing labels still in use) plus the label prefixes that are always
  allowed. A test checks that both files parse and are well formed.
