### Added

- `/me/issues` and `/admin/issues` accept `?report=<id>` and open that report's
  panel on load, so a link can point at one report instead of at the list.
  `<id>` takes the number, the `iss_` id, or the support tracker's key
  (`TEAG-123`, case-insensitive) — the identifier the row is showing is now
  the identifier a link takes. The resolution is shared, so `agnes issue show
  TEAG-123` and the `get_issue` MCP tool take the tracker key too. A tracker
  key is a way to NAME a report, never a way to read one: ownership is
  checked on the row it resolves to, exactly as for an `iss_` id. A tracker
  key that labels two reports resolves to neither rather than to a guess - the
  same lookup serves `comment` and `resolve`, so guessing would redirect a
  write - and the `iss_` id always reaches either one.
  Opening a report by clicking it now puts the same link in the address bar
  (`replaceState`, so Back still leaves the page), written from the canonical
  `iss_` id so one report has one link. A link to a report the caller cannot
  see lands on the list with "That report isn't available" — the same sentence
  whether the report does not exist or belongs to someone else. Any other
  failure (an expired session, a transient 5xx, no answer at all) settles
  nothing about the report, so the drawer and the link both stay.

### Fixed

- Signing in returns you to the URL you asked for, query string included. The
  HTML sign-in bounce built `?next=` from the path alone, so a link to
  `/me/issues?report=42`, `/chat?session=...` or `/chat?agent=...` opened in a
  browser without a session came back to the page with the one thing the link
  was for silently dropped. The three client-side sign-in bounces had the same
  truncation and now send the query string too - and the fragment, which never
  reaches the server at all, so they are the only place that can carry it:
  expiring on `/how-it-works#connect` returns you to that section, not to the
  top of the page.
- A tracker key pushed with stray whitespace is stored canonically and is
  reachable by the identifier shown. The inbound receiver stored the key
  exactly as sent while every surface that hands it back - the drawer,
  `agnes issue show`, the `?report=` link, the MCP tools - trims it, so a
  padded key was visible on screen and matched nothing.

### Internal

- Migration `0131` indexes `UPPER(BTRIM(external_key))` on `issue_reports` (functional,
  partial on `external_key IS NOT NULL`, not unique). Resolving a report by
  tracker key folds case, and a disjunction is only as indexed as its worst
  arm: without it the lookup's `OR` degraded to a sequential scan and took the
  ordinary `iss_...` read down with it. Deliberately not unique - the key
  belongs to the tracker's namespace, so a duplicate stays a resolvable
  ambiguity rather than a failed inbound sync.
