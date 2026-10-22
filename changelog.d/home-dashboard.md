### Added
- **A Home page at `/dashboard`, behind `features.home_dashboard_enabled`
  (off by default; turn it on in `/admin/server-config`).** Switched on, the rail
  gets a Home item above New chat and `/dashboard` opens with a compact hero: a
  one-line greeting with the person's name and a summary whose parts link to
  their sections ("3 things need you", "2 new reports", and "Setup 3 of 6" for
  an admin with setup left). Below it, the shared composer, with suggestions
  built from the person's own pinned numbers, latest report and last chat
  (generic ones fill the rest), opens Chat and sends the question once. "Your
  day" lists agents that need an action, each with the action first (Answer,
  Allow tool, Reconnect, Retry) and run errors in plain words, plus one quiet
  row to connect a calendar or task source that is offered but not connected
  (meetings and tasks themselves come later). "From your agents" shows each
  schedule's latest successful report from the last 7 days as its headline
  sentence with its key figure. "Your numbers" is a compact strip of live tiles
  pinned from artifacts (value, change, trend, source and freshness, with Open,
  Ask why, reorder and remove-with-Undo); tiles held by the security check
  collapse into one slot with "Review and approve" for admins, a failed tile
  says why and offers Retry, and "Add a number" picks from every live-data
  query the person can read. On narrow screens the order is Your day, numbers,
  reports. Off, `/dashboard` keeps redirecting to Chat (or the Library without
  a chat grant). Connecting from Home returns to Home (`origin=home` on
  `/api/mcp/sources/{id}/oauth/authorize`). New patterns `LandingPage` (with
  `LandingJumps` and `LandingBoard`), `MetricTile` (with `MetricTileNotice`) and
  `AskBar` (on `Composer`); `Timestamp` takes `focusable={false}` for rows that
  are one link.
- **Pinned tiles on Home: `/api/me/home/pins` and `/api/me/home/tile-candidates`
  (same `home_dashboard` switch; every route answers 404 while it is off, and 501
  on a DuckDB-backed instance).** A tile pins one named query of an artifact's
  live data, up to 8 per person. `GET /api/me/home/pins` lists them in order with
  `available` and an `unavailable_reason` (`removed`, `no_access`, `query_gone`,
  `no_live_data`; the title of an artifact the caller can no longer read is
  withheld). `POST` pins a query (`201`; `200` if already pinned; `404` for an
  artifact the caller cannot read, `400 no_live_data` / `unknown_query`, `409
  pin_limit`), `DELETE /api/me/home/pins/{id}` removes one, and `PUT
  /api/me/home/pins/order` reorders (`400` unless `ids` is exactly the caller's
  pins). `GET /api/me/home/tile-candidates` lists the queries of the live-data
  artifacts the caller can read, most recently updated first, up to 200 rows.
  Tiles read their numbers from `GET /api/artifacts/{id}/data/{name}`, so each
  reader sees what their own access allows. New table `home_pins` (migration
  `0382_home_pins`, Postgres only).
- **`GET /api/me/home/pins?with_values=true` adds each available pin's
  `last_value`: the query's last stored result, through the same access, audience
  and security-hold checks as `/api/artifacts/{id}/data/{name}`, without running
  the query.** Home paints every tile from it with the first response and its
  "updated" time, then refreshes the tiles in the background without a skeleton.
  A pin the caller can no longer read gets no value.
- **`GET /api/v1/agent-schedules?include_last_success=true` adds `last_success`
  to each row: the schedule's newest succeeded run, in the same narrowed shape as
  `last_run`.** Home's "From your agents" now reads it in one request instead of
  one runs request per agent. Without the parameter the response is unchanged.

### Changed
- **Pages outside Chat fetch the conversation list once on load instead of
  twice.** The rail shares its request with the chat status watcher, the way
  Chat already did.
