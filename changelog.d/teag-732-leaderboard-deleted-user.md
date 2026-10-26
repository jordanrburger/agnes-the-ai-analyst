### Fixed
- **The Activity center leaderboard names a deleted account "Deleted user".** A person whose
  account was deleted showed as a raw user id, with the team "No team" even when the
  leaderboard groups by directory unit; the row now reads "Deleted user" and its team is
  "Not in the directory" there, like everyone else outside the directory. A skill update
  uploaded by a deleted account is credited to "Deleted user" in the Skills section's
  contributors instead of an id.
