### Changed
- Admins now get one Notifications item for every waiting decision instead of one rolling count per queue, for store submissions, verification requests, agent shares, Corporate Memory items, Studio suggestions and issue reports. Each item is titled with its own name, with a short line saying what happened and who it involves (display names, never email addresses), is labelled with what it is, opens that one item (an agent share opens its request under Agents, and the Studio suggestion is highlighted on its page), and is marked Handled for every admin, with who decided it, as soon as any admin handles it. An item that comes back, such as a reopened issue, returns to Needs you as new. Items already waiting when this ships are summarised in one notification per queue ("120 Corporate Memory items from before the Inbox") that shrinks as the backlog is worked through; an old item that comes back later gets its own notification. A queue whose feature is switched off is marked Handled ("Turned off") and, when switched on again, returns as one summary notification rather than one per item. A withdrawn agent share reads "Withdrawn by …".
- The Notifications bell and the Needs you heading now show "99+" instead of the exact number past 99 (the bell used to stop at "9+").
- `corporate_memory.notify_on_new_items` now controls one notification per new Corporate Memory item.

### Internal
- Alembic revision `0232_admin_queue_per_item_since` adds `admin_queue_notification_state.per_item_since` (the per-queue rollout marker) and `0233_admin_queue_backlog` adds `admin_queue_backlog`, the ids summarised as backlog. A new Postgres-only `admin_queue_items` repository reads the waiting items of the six decision queues.

### Fixed
- A waiting admin notification now updates its title as the item changes state, without coming back as unread, and a store submission that passes a new review without an admin reads "Approved by the automatic review".
