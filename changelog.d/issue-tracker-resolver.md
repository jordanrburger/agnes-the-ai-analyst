### Added
- **A report the support tracker resolved now says who resolved it.** The
  admin panel's "Resolved by" line and the reporter's report sheet show the
  person's name, or "Automation" for a tracker automation, once the tracker
  sends `resolved_by` with the resolution on `POST /api/support/changes`.
  The first name is kept, and reopening clears it. Reports resolved before
  the tracker sent a name keep "—" until their ticket changes.
