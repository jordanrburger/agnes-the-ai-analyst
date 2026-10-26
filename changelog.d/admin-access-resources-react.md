### Changed
- **Access by resource is its own page.** `/admin/access/resources` lists everything
  that can be granted, grouped by family and kind, with the groups that hold each
  item, filters for kind, who has it, tier and where a grant came from, and a panel
  to change a group's tier, revoke a grant or share the item with more groups (one
  request for several groups). `/admin/access?by=resource` and the Tables page's
  "Manage access" hand-off now open it.
