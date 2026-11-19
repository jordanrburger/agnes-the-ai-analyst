### Added
- **People shows groups.** A person's panel, profile and hover card list the access groups they are in, each opening a group page with its members, and the org chart has a Group view that lights up one group's members. Everyone signed in sees the groups; the Super admin group shows to nobody but super admins, in or out of super admin mode; Everyone, service-account groups and, in super admin mode, groups that guard internal data stay out, and an admin can keep groups out of People with `people.unlisted_groups` in Instance settings. Also `agnes directory groups`, `agnes directory group` and the MCP tools `directory_groups` and `directory_group`. Behind the `people` switch. See [People](/documentation/people).

### Fixed
- Saving `people.hidden_groups` from Instance settings lowercased and split group names, so the people it should hide showed in People. Check the setting and save it again.

### Fixed
- **Groups.** A group page's member search finds people by their full email and by a unit without a path; `agnes directory group` resolves names containing a slash and follows every page of matches; the org chart's Group view without a chosen group no longer marks a unit's people as members; the Groups list and a group page hide their search while empty.
