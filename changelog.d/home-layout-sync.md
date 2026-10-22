### Added
- **`GET`, `PUT` and `DELETE /api/me/home/layout` store each person's Home
  arrangement on the server, so it follows them across devices (same
  `home_dashboard` switch; 404 while it is off, 501 on a DuckDB-backed instance).**
  `PUT` takes `{layout}`, a JSON object with an integer `version`, up to 16 KB
  (`422 invalid_layout`, `413 layout_too_large`). `GET` answers `{layout, updated_at}`
  with both `null` when nothing is saved, and `DELETE` resets to the default
  (`204`). New table `home_layouts` (migration `0383_home_layout`, Postgres only).
