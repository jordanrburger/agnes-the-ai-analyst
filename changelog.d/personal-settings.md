### Added
- **One Settings place for everything personal.** The account menu's Settings opens
  `/settings`, a side nav of six areas: Profile (name, email, password, groups),
  Notifications (channels, phone, and links to watched artifacts and the artifact
  agent), Connections, Memory, Access (groups, resources, table rules, admin mode)
  and API & CLI (personal access tokens, troubleshooting). Each area is a short page
  with one job instead of one long Profile.
- Each card on Settings › Connections shows the service's logo, matched to the MCP
  catalog by URL and then by name; `GET /api/me/connections` returns
  `catalog_slug` for it. `SectionCard` takes a `leading` slot for the logo.
- `DetailPage` and `IndexPage` take a `nav` slot that renders the page beside a
  `SideNav`; `IndexSection` takes `headless` for a list inside a card that already
  titles it.

### Changed
- **The account menu is down to Settings, Your activity, Theme and Sign out.**
  Profile, Change password, My connections, What Agnes remembers, My watches, Your
  artifact agent and My reports left it; My reports stays in the Help menu, and the
  rest live in Settings or are linked from it.
- `/me/profile`, `/me/connections` and `/me/memories` redirect to their Settings
  area, keeping the query string; old `/me/profile#tokens`, `#notifications`,
  `#admin-mode` and the other section links land on the matching area. Links across
  the app, the CLI and the docs point at the new addresses.
- The Password row shows only for accounts that sign in with a password, so people
  who use single sign-on no longer get a Change password page with nothing to
  change. `GET /api/me/profile` returns `account.has_password` and
  `account.can_change_password`.
- The notification channels no longer list the macOS app, which had no way to link.

### Removed
- The Jinja copy of the Profile page (`/_legacy/me/profile`) and its templates.
- The Profile page's "Your stack" link. It was navigation, not a setting, and the
  Library offers the same filter.
