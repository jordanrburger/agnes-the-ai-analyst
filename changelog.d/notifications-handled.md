### Added
- **Notifications now show when the work behind them is already handled.** An
  access request notification is marked **Handled** once the request is
  approved or declined, whoever decided it, or replaced by a newer request, so
  an owner no longer sees an unread request an admin already answered. A
  handled notification stays in the list but no longer counts on the
  Notifications badge, and **Mark all as read** counts only what the badge
  showed. `GET /api/notifications`, `agnes notifications list` and the
  `notifications_list` MCP tool return the new `resolved_at` field, and
  `unread=true` leaves handled items out. Postgres app-state only, like the
  rest of the inbox.

### Fixed
- **Admin notifications reach people only.** Corporate Memory review and Agent
  Wallet notices no longer go to the accounts Agnes runs on its own behalf,
  such as the scheduler, which sits in the Admin group but has nobody behind it.
  Service accounts an admin deliberately gave wallet access keep receiving
  wallet notices.
