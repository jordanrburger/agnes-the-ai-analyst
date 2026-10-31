### Added
- **Coordinators and admins can send an issue report support declined, or one withdrawn from support, to the
  support tracker again by reassigning it there.** Behind the new `issue_relink` rollout switch (off by default; needs
  `issue_responders`, `issue_triage` and its rubric on, and a support intake that takes relinks on `op: "rebind"`).
  The move records a `relink` with its reason and lifts the key's release at once, nothing files the report as a new
  ticket meanwhile, the outbound sender asks the tracker to take the report again (naming the released key and who
  sent it), retried until it answers, and the report is linked to the key the tracker answers: the same ticket
  reopened, or a follow-up. Held replies and files then go there. A withdraw still waiting for its answer refuses the
  move (`409 withdraw_pending`), and a decline support already sent and sends again no longer declines the report a
  second time. The responder panel explains the move and shows "Sent to support again" in the history. Off:
  `409 declined_by_support` / `409 withdrawn_from_support`, as before. See `docs/issue-reporting.md` (#6157).

### Fixed
- **A support tracker ticket filed while its report was reassigned away is withdrawn with a reason again.** The
  withdraw sent for that ticket carried an empty reason when the report's newest move had none, and the support
  intake refuses an empty reason for good, so the ticket stayed open; it now says the report left the support
  tracker while it was being filed.
