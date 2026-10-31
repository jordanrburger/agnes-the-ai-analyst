### Added
- **Coordinators and admins can take an issue report back from the support tracker by reassigning it.** Behind the
  new `issue_withdraw` rollout switch (off by default; needs `issue_responders`, `issue_triage` and its rubric on, and
  a support intake that answers `op: "withdraw"`). Moving a report the tracker holds to a group or the coordinators
  records a `withdraw` move and releases the ticket's key at once, so no reply or file is sent to that ticket and its
  later changes apply nothing; the outbound sender then tells the tracker to close the ticket as withdrawn, retried
  until it answers, and the report's link is cleared on the answer. The responder panel explains the move, shows the
  withdraw's state and outcome, and the coordinators see, read and reply to the tracker's reports under Assigned to
  my teams. Off: `409 withdraw_not_available`, as before. See `docs/issue-reporting.md` (#6136).
