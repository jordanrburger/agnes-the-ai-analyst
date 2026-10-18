### Added
- **Admins can import an org snapshot, and the Activity center leaderboard
  groups people by it.** `POST /api/admin/org-snapshot` (CLI
  `agnes admin org-snapshot push <file.json|file.csv> --source <name>`)
  stores each person's manager, tribe, team, STeam leader and title from an
  outside directory, matched to Agnes users by email; each push replaces the
  previous one from the same source, and rows that match no user are counted
  and listed, never stored. `GET /api/admin/org-snapshot` (`agnes admin
  org-snapshot status`) shows what is stored. While a snapshot exists, the
  opt-in leaderboard (switch `activity_leaderboard`) labels people and builds
  the Teams panel from their team, else their tribe, else
  "<Source> org team empty" (for example "Brain org team empty" for source
  `brain`), instead of from groups. Postgres app-state only.
