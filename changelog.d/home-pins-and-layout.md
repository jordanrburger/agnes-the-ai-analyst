### Added
- **Numbers on Home (same `home_dashboard` switch).** "Your numbers" is a strip of live
  tiles pinned from artifacts' live-data queries (value, change, trend, source and time,
  with Open, Ask why, reorder and remove with Undo); Add a number shows each query's
  current value, and a tile that fails to load says why in plain words. Pinned numbers
  feed the day line, the morning brief and the starter questions, and a Numbers first
  layout joins My day and Inbox zero. API: `GET`/`POST /api/me/home/pins`,
  `DELETE /api/me/home/pins/{id}`, `PUT /api/me/home/pins/order` and
  `GET /api/me/home/tile-candidates` (404 while the switch is off, 501 on DuckDB). New
  table `home_pins` (migration `0386_home_pins`, Postgres only).
- **Pin to Home from a chat answer.** When an answer's query returns a single number, the
  answer's action row offers Pin to Home, which makes a private, owner-only live-data
  artifact for that query and pins it (`POST /api/me/home/pins/from-query`, people only).
  Such an artifact is exempt from live-data author approval and the security hold only
  while it stays private, script-free, owned by the person who pinned it and holds only
  the pinned statement (`src/artifacts/owner_only_data.py`) and the `home_dashboard`
  switch is on; anything else brings the normal rules back. The chat starters read pins
  only while pinning to Home is available. Each person can hold 20 live chat-pin artifacts, pinning is rate
  limited, and removing such a pin moves its artifact to the bin (Undo brings it back).
- **Your Home arrangement follows your account.** `GET`, `PUT` and `DELETE
  /api/me/home/layout` store it on the server (409 for a save based on an older copy,
  including one made before a reset; person credentials only); Home shows this browser's copy at once, then picks up a
  newer one. New table `home_layouts` (migration `0387_home_layout`, Postgres only).
