### Added
- **A marketplace's git token now carries an expiry Agnes warns from.** The
  admin page's token form, `POST`/`PATCH /api/marketplaces` and the new
  `agnes admin marketplace set-token <slug> --expires-at` record when the
  credential expires (never the token itself); the admin table, the API
  listing (`token_expires_at`, `token_expires_in_days`, `token_expiry_status`)
  and `agnes admin marketplace list` show the countdown, turning amber seven
  days before and red once it has passed, and every sync logs a warning while
  the token is expiring or expired. Postgres app-state backend only; the
  frozen DuckDB backend answers a typed `501` to a write that carries an
  expiry. `docs/marketplace.md` → *Durable credentials* says which credential
  to use per host.

### Changed
- **A marketplace sync the host rejects for its credential now says so.** The
  recorded failure reads `credential rejected: check the marketplace token
  (set by X on Y, expires Z)` followed by the git error, instead of the bare
  git error, so the next admin sees the cause without reading container logs.
