### Fixed
- **The Activity center lists a skill only once at least 3 people used it.**
  The Skills section on `/me/activity` (behind `activity_skills`) ranked every
  skill by invocations, so a local project skill one person runs all day
  topped the list and showed everyone in the workspace what that person works
  on. A skill now needs at least 3 distinct people in the selected period
  before it is ranked, and the top 10 is filled from skills that qualify.
  People are counted by account, so a session recorded without a linked
  account never makes one person count twice. The weekly new and updated
  items and the top contributors are unchanged.
