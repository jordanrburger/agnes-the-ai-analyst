### Added

- Owners can share their own agents from the Agents page. "Share…" in a card's menu, the sharing count in a card's footer, and the Share button in the builder header all open the same dialog the Library uses, which explains that the agent answers people with the owner's access. A dot on the count and the button marks a group waiting for approval (amber) or declined (red), with details on hover. Fixes TEAG-292.
- Content → Agents lists owners' share requests on each agent's row, with Approve and Decline next to the agent's owner and reach. A strip counts what is waiting, and a "Waiting for approval only" filter narrows the table. Approving a share with everyone asks for confirmation, and declining takes an optional reason. The admin home's "Agent shares to approve" card now links there.
- Clicking an agent on Content → Agents opens a panel listing who can use it and who granted each group, and how. Below that is a timeline of every request, approval, decline (with its reason) and removal, with who did it and when (`GET /api/admin/agents/{id}/sharing-history`).
- The owner hears back on every decision by email and Slack or Telegram, as with artifact access requests. A declined group shows who declined it and why in the share dialog, and the red dot clears once the owner has seen it (`POST /api/sharing/agent/{id}/declines/seen`).

### Changed

- The agent builder header ranks its actions. Save is the one primary button, Mark ready shows only while the agent is a draft, and Delete and Revert to draft moved into a "⋮" menu. Share has a stable label with a count badge.
- The Submissions page and its nav entry now say "agent templates", and the subtitle points to Agents for share requests.

### Fixed

- A request to share an agent no longer waits in a queue no admin can see. Requests used to appear only on the Moderation & Trust page, which is off by default, so the admin home card hid itself as well.
- Granting an agent to a group on the Access page (or with `agnes admin grant`) now approves that group's waiting request instead of leaving it open, and removing a group there is recorded in the agent's history.
- Unticking a group that is still waiting for approval withdraws the request. Deleting an agent withdraws its waiting requests, and an admin's own share closes them. Withdrawals are audited as `share_request.withdrawn`, and approve and decline decisions are now registered audit actions.
- The menu on agent cards sometimes never appeared when the agent list loaded before the menu component, leaving no way to delete an agent from its card.
- Notice strips on admin pages now disappear when they are hidden.
