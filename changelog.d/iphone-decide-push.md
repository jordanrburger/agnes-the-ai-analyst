### Added
- **A few approvals can be answered from the iPhone notification without opening the app.** Only
  requests on the server's allowlist of reversible actions inside the product (creating a private
  artifact or a data app draft, remembering a personal note, following, snoozing, marking a
  notification read), classified from the full request whether or not approval levels are switched
  on, get the `AGNES_APPROVAL` category and `actions: "decide"`, so an app that registered the
  `approval_actions_v1` capability offers Approve, Deny and Review. Every other approval and every
  question keeps today's notification. On such an app an approval notification names the action in a
  line the server writes itself, never the agent's reason. Approval cards also carry `decidable`. See
  [Push notifications](/documentation/push-notifications).
