### Changed
- **Okta groups appear before their members sign in.** With Okta reading memberships per group,
  every group the prefix finds is now created right away with no members, so an admin can give it
  access ahead; members join on their next group sync and nothing is deleted. An instance that set
  `features.okta_groups_upfront` to `false` keeps the old behaviour, where a group appears with its
  first synced member.

### Fixed
- **Full data access can't be granted to a group a directory sync manages, even while it is empty.**
  Its members come from the directory, so the grant would never have applied to them.
