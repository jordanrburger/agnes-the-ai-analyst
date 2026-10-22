### Changed
- **Access is a list of groups beside the open group.** `/admin/access` lists the
  groups (Everyone first, built-in groups last) beside the open group, which shows
  its members and what it can use: add people or invite someone without an account,
  remove admin-added members, change a grant's tier, revoke a grant, review agent
  shares waiting for approval, and grant several things at once from one picker.
  New groups, renames and deletes happen on the same page. Links with `?group=`
  open the same group; the person view (`?lens=simulate`) opens the previous page
  at `/_legacy/admin/access` until it moves to the person's page.
