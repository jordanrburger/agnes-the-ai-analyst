### Added
- **An approval push notification can be answered from the iPhone without opening the app.** When the
  server classifies an approval as not critical, from the full request and whether or not approval levels
  are switched on, its push notification gets the `AGNES_APPROVAL` category and `actions: "decide"`, so
  an app that registered the `approval_actions_v1` capability offers Approve, Deny and Review. Critical
  approvals (sending mail, sharing with everyone, deleting an agent, ...), approvals the classifier could
  not judge and questions keep today's notification. On such an app an approval notification shows what
  is being approved, at most 120 characters with secrets removed, instead of the chat's title. See
  [Push notifications](/documentation/push-notifications).
