### Added

- `/me/issues` and `/admin/issues` accept `?report=<id>` and open that report's
  panel on load, so a link can point at one report instead of at the list.
  `<id>` takes the number or the `iss_` id, the same as `agnes issue show`.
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
  was for silently dropped. The two setup partials that bounce to sign-in from
  the browser had the same truncation and now send the query string too.
