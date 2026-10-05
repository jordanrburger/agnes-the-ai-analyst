### Changed
- **`/admin/semantic-sources` is now a React page**, composed from the shared
  `IndexPage`/`IndexBody`/`SectionTabs`/`SidePanel`/`ConfirmAction` patterns,
  with the same create/sync/enable-disable/delete flows as before. The Jinja
  original still answers at `/_legacy/admin/semantic-sources`.
