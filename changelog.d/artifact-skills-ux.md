### Changed
- **The Artifacts agent know-how (`artifact-publisher` plugin 1.2.0, also
  served at the reader host's `/skill`) is rewritten for correctness and
  completeness.** A short decision core plus on-demand references (every
  tool with its CLI command and REST route, reader-host routes, design
  systems, notifications, errors and limits). Agents now load visualization
  libraries from `/_static/` instead of inlining copies, keep live queries
  and the design system across updates, create remote-table dashboards in
  an order that works, share with named people, report correctly who can
  open a link, and handle public links, expiry dates, watches, public
  snapshots and every common error. `agnes update` reinstalls it.

### Fixed
- **Updating a branded artifact through MCP no longer drops its design
  system.** `artifact_update` now takes `design_system`, like the REST API and
  `agnes artifact update --design-system`; a version published without it
  still clears the artifact's design-system provenance, so an agent resends
  the artifact's current one.
- **A live-data dashboard left open keeps loading data past 15 minutes.** The
  in-document helper renews its short-lived data token before it expires
  (`POST /p/{share_id}/data/token`), and the server re-checks the reader's
  access on every renewal. When access has changed or the page slept past
  the token's expiry, the status bar says "Reload this page to reconnect
  live data" (even when the reader menu is turned off) instead of silently showing figures that stopped updating.
- **Panels that load at the same time no longer run the same refresh twice.**
  Concurrent `Agnes.refresh()` calls, including the automatic one a
  per-reader (`viewer`) artifact makes for a query not yet run, share one
  request, so the query bundle runs once against the warehouse.
- **A refresh that takes longer than a minute still updates the page.** The
  helper keeps following a slow shared refresh until it finishes and then
  redraws, instead of giving up after 60 seconds. A short network or server
  hiccup while renewing live-data access is retried rather than
  disconnecting the page.
- **Replies to artifact comments accept the same length everywhere.** The API
  refused replies over 8,000 characters while the reader page accepted up to
  10,000; both now use the 10,000-character limit.
