### Fixed
- **A report whose reporter is the only member of the responder group triage picks goes to the
  coordinators instead**, with the reason in its responder history, so it no longer sits in the queue
  of the person who filed it; `responder.changed` names the coordinators. A reporter no longer gets a
  Needs you item, for an assignment or a reply, on their own report while someone else can take it.
  A held report is checked when the answer-first hold routes it. Manual reassignment is unchanged.
