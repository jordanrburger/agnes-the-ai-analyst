### Added
- **People can link their Microsoft Teams account to Agnes.** Behind the
  `teams_bot` switch, the new `/teams/bind` page shows which Teams account a
  one-time link from the Teams bot belongs to and links it to the signed-in
  account once the person confirms (`POST /api/teams/bind/preview` and `POST /api/teams/bind`). A link
  works once and for 10 minutes. Needs the Postgres database. The bot does not
  send these links yet. Guide: `/documentation/admin-teams`.
