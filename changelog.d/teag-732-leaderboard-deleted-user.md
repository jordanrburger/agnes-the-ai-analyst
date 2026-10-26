### Fixed
- **The Activity center leaderboard names a deleted account "Deleted user".** A person whose
  account was deleted showed as a raw user id, with the team "No team" even when the
  leaderboard groups by directory unit; the row now reads "Deleted user" and its team is
  "Not in the directory" there, like everyone else outside the directory. In the Skills
  section's contributors, a skill update uploaded by a deleted account other than the skill's
  owner is credited to "Deleted user" instead of an id; a deleted owner keeps the owner name
  stored with the skill.
