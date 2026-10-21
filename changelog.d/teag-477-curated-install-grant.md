### Fixed
- **Adding a curated plugin no group of yours is granted is now refused instead
  of silently never arriving.** Admins could subscribe to any plugin, but the
  served marketplace only delivers granted ones, so the plugin showed as "In
  your stack" and never reached Claude Code. Install (web, API, `agnes
  marketplace add`, `agnes library add`) now answers 409 "grant it to one of
  your groups first", and the plugin detail's installed and installable state
  follows the grant. Subscriptions left without a grant are listed as
  "Subscribed, not delivered" with the reason by `agnes my-stack show` and
  `agnes refresh-marketplace` (`GET /api/my-stack` field `undelivered`), and the
  `marketplace.git_fetch` audit row records the included and dropped plugins.
  `agnes admin activity --user` help now says it matches the exact user id.
