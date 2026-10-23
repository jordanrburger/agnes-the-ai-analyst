### Added
- **Skill checks and apply.** Skill proposals drafted from low-success Topic
  Findings are now checked before review. Each is run on the default agent
  with and without the drafted skill, using rubric checks phrased from the
  Topic's requests, inside the daily memory check budget and after memory
  proposals. A skill whose checks made something worse can only be rejected.
  An admin's approval applies it:
  - a new skill is published to the Store as an organisation skill, after the
    Store's safety review. It is listed for everyone once the review passes,
    and installed for the groups the admin picks;
  - an update to a Store skill becomes a new version under review;
  - an update to a curated-marketplace skill is shown with its file path for
    the maintainers.

  Never applied automatically. API: `groups` and new refusals on `PATCH
  /api/memory/proposals/{id}`, and `skill.applied` on proposals. CLI: `agnes
  admin memory proposals approve --group`. Off by default behind
  `session_analysis.skill_proposals.apply`. Postgres app-state only.
