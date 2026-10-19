### Added
- **An admin can refresh one person's SharePoint group memberships now.** `agnes admin sharepoint access
  membership-refresh --user <user-id>` (`POST /api/admin/sharepoint/users/{user_id}/membership-refresh`) marks
  that person's Membership Snapshot due and starts the users refresh of every SharePoint connection in their
  tenant; the person reads by their current Entra and Microsoft 365 groups within seconds, also while a
  permission walk runs (#4617).
- **Refresh memberships now** in a SharePoint connection's *Document permissions* drawer on the data sources page.
- New setting `sharepoint.access.membership_refresh_interval_hours` (default 2, 1–24) for the scheduled refresh
  of each person's Membership Snapshot, editable in `/admin/server-config`. It used to follow
  `sharepoint.access.refresh_interval_hours`, which now governs only the ACL Set refresh; with Refresh Now an
  admin can raise it to make fewer Graph calls.

### Changed
- `agnes admin sharepoint access membership-refresh <connection-id>` now marks every linked person of the
  connection's tenant due and refreshes them at once; before, it refreshed only people already due, usually
  nobody (#4617). The audit record `sharepoint.membership_refresh_requested` carries `params.scope`
  (`connection` or `user`).
- People marked due go first in the Membership Snapshot refresh, newest mark first. A connection's users refresh runs under its own lease and no longer waits
  for permission walks and ACL refreshes.

### Fixed
- **A person whose Entra account was deleted no longer keeps SharePoint access for up to a day.** When Graph
  answers `404` for the account, the next refresh stores an empty snapshot with the account disabled; before,
  the old snapshot was kept until `sharepoint.access.max_age_hours`.
- A failed users refresh no longer records every due person as failed; only the people it actually tried.
- **A membership refresh no longer waits behind a permission walk for Graph capacity.** In the `document` read
  model, walks, ACL refreshes, deltas and site-group reads now use at most 90 % of
  `sharepoint.access.rate_limit_ru_per_minute`, leaving the rest for membership snapshots (the `collection` model
  is unchanged), and a request the limiter turns away no longer counts against the minute's
  budget (waiting requests used to fill it, which also made the existing content-delta reserve ineffective).
