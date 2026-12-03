### Added
- **The triage rubric can say what the coordinators take on purpose.** An
  optional `coordinators_description` on the rubric, set with
  `agnes admin issue rubric set` and shown by `rubric show`, is read by triage
  on the coordinators' line, so a kind of report (such as an action only an
  admin can run) goes to them without a "Does not take" line on every team.
  Without it, triage works as before.
