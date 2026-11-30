### Changed
- **Per-reader report refresh spends less time on table-access checks.** Within one refresh of one reader, the certified-input entries work out which tables that reader may query once and reuse it for the rest of the refresh (at most 10 minutes), instead of recomputing it for every query. Admin, paused-elevation, view-as, super-admin and token-surface checks still run on every query.
