### Changed
- **The operator webhook mirror now links to the report, not just names the
  CLI command.** Every filed report's summary ended at
  `Show: agnes admin issue show 42`, so an operator reading it in Slack had no
  way to open the queue without switching to a terminal. The `Show:` line now
  carries both routes on one line: `/admin/issues?report=<number>`, which
  opens that report's drawer, followed by the same CLI command for whoever is
  already in a terminal, and marked `(admin)` because both routes are — a
  reader in the channel who is not in the `Admin` group learns that before
  the click rather than on a 403 page. The link uses the same base URL the
  screenshot line
  does (`server.public_url` when set, else the request's own base), and
  `?report=` is local Agnes routing, so it works the same on an instance with
  no support tracker configured.
