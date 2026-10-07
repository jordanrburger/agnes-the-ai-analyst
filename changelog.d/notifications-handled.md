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
- **Admins hear about waiting work in Notifications.** Every admin keeps one
  notification per admin queue with work waiting: store submissions and
  verification requests, agent shares to approve, Corporate Memory review,
  Studio suggestions and open issue reports, the same counts as the decisions
  on `/admin`. Open issue reports are new on `/admin` and in the admin
  navigation counts too, while issue reporting is switched on. It updates
  its count, comes back as unread when the queue grows and is marked handled
  for every admin when the queue is empty. The new `admin-queue-notifications`
  job checks every 5 minutes. It replaces the Corporate Memory notification the
  collector sent after each run, which added a new notification every time;
  those older notifications are marked handled on upgrade, and
  `corporate_memory.notify_on_new_items` still turns that queue's notification
  off. On the first check after upgrading, each admin gets one unread
  notification for every queue that already has work waiting.
- **The Notifications badge stays current on every page.** It used to update
  only when a page loaded or on the Notifications page itself. It now refreshes
  every minute while the tab is visible, and as soon as you come back to the
  tab.

### Fixed
- **Admin notifications reach people only.** Admin queue notifications and
  Agent Wallet notices never go to the accounts Agnes runs on its own behalf,
  such as the scheduler, which sits in the Admin group but has nobody behind it.
  Service accounts an admin deliberately gave wallet access keep receiving
  wallet notices.
