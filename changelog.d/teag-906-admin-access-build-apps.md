### Fixed
- Access is back to letting a team build apps the way the admin guide describes:
  every group except Everyone has a "Can build apps" switch again, the admin
  overview's "Choose a group" opens Access with one chip per group, and
  capabilities such as "Build apps" come first in the Grant access dialog.
  These went missing when Access moved to the new page.
- `/admin/access?by=resource`, `?resource=table:<id>` and the other retired
  Access addresses redirect permanently (308) again instead of temporarily
  (302), so bookmarks and clients update to the new address.
- Revoking or deleting a group with one member now says "1 member … loses"
  instead of "1 member … lose".
