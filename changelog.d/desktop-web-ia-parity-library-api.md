### Added
- **`GET /api/library` and `agnes library list`** — the same unified Library
  the web `/library` page shows (Knowledge and Capabilities, with owner,
  sharing and access state per row) is now reachable over REST and the CLI,
  paged with an opaque cursor. `agnes stack`, `agnes marketplace`,
  `agnes my-stack` and `agnes catalog` are unchanged and remain the
  specialist commands; the new surface is a read-only façade over the same
  server model.

### Fixed
- **Hardening: an agent-scoped Personal Access Token (PAT) is now correctly
  classified as an agent credential everywhere, not silently read back as a
  full-authority session.** `generated_for.credential` (and every other
  `classify_credential` consumer) previously misread a durable agent PAT as
  a regular session — the widest authority any credential holds — because
  nothing stamped its kind onto the resolved user. No route accepted agent
  PATs before this change, so this was latent, not exploitable; it is fixed
  now so it stays correct as new routes are added.
