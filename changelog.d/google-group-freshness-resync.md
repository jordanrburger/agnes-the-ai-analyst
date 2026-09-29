### Fixed
- **Google Workspace group changes now reach Agnes within 15 minutes, in both
  directions.** Before, a user's synced groups were refreshed only at Google
  sign-in (sessions last 30 days) or when an access check denied them — so a
  person added to a group did not see newly granted items on list pages
  (Marketplace, Data packages, Library), and a person removed from a group kept
  its access until they next signed in with Google. Every authenticated request
  of a human Google user (web session, PAT, CLI, MCP) now schedules a background
  resync once their last one is older than 15 minutes; the request itself is not
  slowed and proceeds on the current snapshot, the next one sees the change.
  Admin SDK cost is at most one Directory call per active user per 15 minutes; a
  failed call keeps the previous memberships and is not retried inside the
  window. A user whom Google still lists in groups, but in none matching
  `AGNES_GOOGLE_GROUP_PREFIX`, loses their synced memberships (the same user
  would be refused at sign-in). A resync that changes memberships writes an `auth.refresh_groups`
  audit row (`trigger: freshness`, `added`, `removed`); a no-op sync writes
  none. Postgres app-state only (new table `google_group_sync_state`, migration
  `0170`); on the DuckDB backend behaviour is unchanged. See
  `docs/auth-groups.md` → *Refresh semantics*.
