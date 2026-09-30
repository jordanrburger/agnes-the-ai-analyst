### Changed
- **"Report a problem" is now off by default.** The rail/user-menu entry,
  its dialog, `/me/issues` and `/admin/issues` shipped ahead of an agreed
  support channel and reached every instance with no way to withhold it.
  A new `issue_reports` switch (default off) turns it back on per instance
  in `/admin/server-config`, live, no restart — the API (`/api/issues/*`)
  and any report already filed are unaffected either way.
