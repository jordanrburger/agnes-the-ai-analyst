### Added
- **Skill proposals from Topic Findings.** After each Topic Findings run,
  a `skill-draft` job reads every open low-success Topic Finding on a
  Conversation Topic and decides whether its failures are procedural (how
  to do the work, not what is true). The decision and its reason are
  recorded on the finding. When the failures are procedural, it drafts a
  skill, or an update to an existing marketplace or Store skill, as an
  improvement proposal with `target_kind=skill` that admins review on the
  Improvement page. Proposals carry no conversation keys or counts of
  people; drafts that copy conversation text are refused, and contact
  details are redacted. They are never applied automatically,
  and until skill checks land they can only be rejected (approving answers
  `409 skill_apply_unavailable`). API: `GET
  /api/memory/proposals?target_kind=skill` and `routing` on Topic Findings.
  CLI: `agnes admin memory proposals list --target skill`. One LLM call per
  finding, none when the failure types alone rule a skill out. Off by
  default behind `session_analysis.skill_proposals.enabled`. Postgres
  app-state only.

### Changed
- `agnes admin session-analysis findings list` now lists open and acted-on
  Topic Findings by default, as the Topic Findings tab does, so a finding
  with a skill proposal no longer drops out of the default list.
