### Added
- **Admins can import the directory, and the Activity center leaderboard
  can group people by their unit.** `PUT /api/admin/directory/sources/{source}` (CLI
  `agnes admin directory import <file.json|file.csv> --source <name>`)
  stores each person's unit, the units above it, their manager's email and
  their title, keyed by email, so people who have not signed in yet are kept
  and listed as not yet visible. `GET /api/admin/directory/sources`
  (`agnes admin directory sources`) shows what is stored. Everyone signed in,
  and an agent working for them, can read one person's card or one unit
  (`GET /api/directory/person`, `GET /api/directory/unit`; `agnes directory
  person|unit`; MCP tools `directory_person` and `directory_unit`). The new
  setting `instance.activity_leaderboard_teams` (`groups`, the default, or
  `directory`) decides where the opt-in leaderboard (switch
  `activity_leaderboard`) takes its team labels and Teams panel from; under
  `directory`, people the directory does not know are "Not in the directory".
  The directory never grants access. Postgres app-state only. Off by default
  behind the rollout switch `directory` (`features.directory`): while it is
  off these routes answer `409 directory_disabled`, the two MCP tools are
  hidden and the leaderboard takes its teams from groups.
