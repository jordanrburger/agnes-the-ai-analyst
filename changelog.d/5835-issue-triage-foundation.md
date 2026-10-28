### Added
- **Issue reports can be assigned to a responder before anything reaches the
  support tracker** (behind the `issue_triage` switch, off by default). An
  admin defines a rubric of responders, each an instance group or the support
  tracker, and a coordinators group behind the default responder
  (`agnes admin issue rubric show|set`, `GET|PUT /api/admin/issue-triage/rubric`).
  While it is on, a new report waits for triage from the moment it is filed, a
  background job assigns it, and only a report assigned to the support tracker
  is sent there. Every decision is the default responder until a classifier is
  added. A report withheld from outside services goes straight to the
  coordinators, and the new-instance doctor warns when the coordinators group
  has no active members. Reports filed before the rubric was switched on are
  sent as before. See `docs/issue-reporting.md`.
