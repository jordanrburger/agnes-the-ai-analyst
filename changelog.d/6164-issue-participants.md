### Added
- **People besides the reporter can take part in an issue report.** Behind the new `issue_participants` rollout
  switch (off by default). The reporter, a responder of the report or an admin adds a user of this instance by
  email, at most 20 per report (`POST /api/issues/{id}/participants`, the report's Participants section,
  `agnes issue participants add`, MCP `issue_participant_add`). A participant sees the report as the reporter does,
  with its comments, page and screenshot, replies on it, gets the reporter's reply and status notifications, finds it
  under **Shared with me** on My reports (`GET /api/issues/shared`, `agnes issue shared`, MCP `shared_issues_list`)
  and reads its rows in the `agnes_issues` and `agnes_issue_comments` analyst tables. A participant can leave, and
  the reporter, responders and admins can remove one; every add and removal is kept in a history only responders and
  admins see. For a report the support tracker holds, participants are added to and removed from the ticket
  (`op: "participant"`, retried until answered), their replies go there as participant comments, and the tracker's
  own request participants join the report when their email is a user of this instance (others are skipped and named
  in the push answer's `skipped_participants`; no user is created). Turn it on only once the support intake takes
  participants. Off: only the reporter, responders and admins see a report, as before. See
  `docs/issue-reporting.md` (Participants) (#6164).
