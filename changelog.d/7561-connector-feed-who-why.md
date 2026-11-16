### Added
- **The Issue Connector feed says who resolved a report and why it moved.**
  `status.changed` carries `by` (the staff member, the support tracker or the
  reporter who resolved it, or null for an automatic resolve), and
  `responder.changed` carries the move's kind and reason from the responder
  history. Both keys are additive.
