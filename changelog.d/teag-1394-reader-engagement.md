### Added
- **See time and scroll for each load of a public artifact link.** With Access
  analytics on, a public-link reader with no reader-host session now produces a
  visit with its UTM label, Page, active time and furthest scroll position, in
  `GET /api/artifacts/{id}/visits`, `agnes artifact visits` and the MCP tool
  `artifact_visits`. `agnes artifact utm-link` and `artifact_utm_link` build a
  labelled link, and the opt-in webhook event `engagement` sends a visit's numbers
  when it closes. The numbers are untrusted telemetry from the reader's browser.
  No rollout switch: artifacts that already have Access analytics on start
  measuring on deploy, and their readers see the longer notice "Reads, time and
  scroll depth are recorded". Closed visits are kept for
  `retention.artifact_visits_days`, 365 by default. See `docs/artifacts.md` ->
  *Visits: time and scroll on public links*.
