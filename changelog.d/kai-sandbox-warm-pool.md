### Added
- **A warm pool for kai-agent chat sandboxes (`KAI_SANDBOX_WARM_POOL`, default
  0 = off).** A create otherwise pays for a container start plus envd's TLS
  boot while a user waits on their first message; with a pool the sidecar keeps
  N pre-started containers and a create adopts one with a `docker rename`.
  Measured on a dev VM against the real sandbox image: **592 ms → 45 ms**
  median over 8 creates each way. Docker cannot
  re-label a running container, so the rename is the whole mechanism — a spare
  is minted with the sandbox id it will keep, so its `agnes.kai-sandbox.id`
  label and `KAI_SANDBOX_ID` need no rewriting. The pool starts at most one
  container per tick, replaces a spare older than
  `KAI_SANDBOX_SPARE_MAX_AGE_S` (6 h), retires one left over from the previous
  `KAI_SANDBOX_IMAGE` so a deploy is never half-applied, never hands out one
  whose envd stopped answering, and drains itself when the knob goes back to 0.
  See `docs/cloud-chat.md` → *Warm pool*.
- Each create now logs how it was served and how long it took —
  `created (adopted from the pool, … ms, container …)` or `created (cold
  start, …)`.
