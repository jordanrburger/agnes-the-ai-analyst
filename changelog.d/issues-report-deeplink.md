### Added

- `/me/issues` and `/admin/issues` accept `?report=<id>` and open that report's
  panel on load, so a link can point at one report instead of at the list.
  `<id>` takes the number or the `iss_` id, the same as `agnes issue show`.
  Opening a report by clicking it now puts the same link in the address bar
  (`replaceState`, so Back still leaves the page). A link to a report the
  caller cannot see lands on the list with the server's own wording, which
  reads the same whether the report does not exist or belongs to someone
  else.
