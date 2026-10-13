### Added
- **SharePoint document permissions are now read, not yet used.** `agnes admin sharepoint access walk
  <connection>` walks every library a SharePoint connection's scopes cover,
  reads who may open each folder and file with its own permissions, and links every held document to the
  permissions that apply to it. Members of Entra groups, owners of Microsoft 365 groups and SharePoint site groups
  are kept as membership snapshots of everyone who signs in through the Microsoft SSO sign-in, renewed in the
  background once a walk has run. A *Document permissions* panel (and `agnes admin sharepoint access status`) shows
  walks, ignored permission entries, documents with redeemed organization links, membership snapshots and readiness
  for the `document` read model; *Check consent* (`agnes admin sharepoint access consent-check`) tests the
  read-only Microsoft consent the feature needs. The panel and its buttons (*Read permissions now*, *Check
  consent*) appear on a connection's card only once a walk of it has started or the `document` read model is on,
  so the first walk is started from the CLI. Nothing runs until an admin starts a walk, and who can read what
  does not change in this release. A person's login in an ignored-entry log line is masked.
- New `sharepoint.access` settings: `rate_limit_ru_per_minute`, `refresh_interval_hours`, `max_age_hours`.
- `agnes admin relink-identity <email>` (`POST /api/users/{user_id}/identity-relink`) removes a person's linked SSO
  identity and SharePoint membership snapshot, so their next sign-in links the identity it asserts.

### Changed
- A sign-in through the SSO provider from another tenant than the one an account is linked to is now refused with
  `sso_identity_conflict` instead of silently replacing the link; an admin relinks it. Moving the SSO sign-in to
  another tenant therefore needs a relink of every person who signed in before. Moving it to another protocol (for
  example from Okta to Entra) still replaces the link at the next sign-in.

### Internal
- Alembic revision `0280_sharepoint_permission_store` (Postgres only) adds eleven empty tables: `sp_drives`,
  `sp_acl_sets`, `sp_acl_set_principals`, `sp_acl_entry_exclusions`, `sp_file_bindings`, `sp_site_policies`,
  `sp_site_policy_principals`, `sp_membership_snapshots`, `sp_membership_snapshot_members`,
  `sp_site_group_snapshots`, `sp_site_group_snapshot_members`. New job kinds `sp-acl-walk` and
  `sp-membership-refresh`, both on the light lane and time-sliced: a walk works in 50 s slices, keeps its delta page
  link, staged items and permission reads in Postgres (Alembic revision `0281_sharepoint_walk_staging`:
  `sp_drives.walk_checkpoint`, `sp_walk_items`, `sp_walk_reads`) and resumes from that checkpoint after a restart;
  the refresh only enqueues `sp-membership-part` jobs, one per site and one for due users, each stopping after 45 s
  and continuing in a new job. None of them runs until an admin starts a walk. `sharepoint-origin-classify` moves
  from the light lane to the extraction lane.
