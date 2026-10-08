### Added

- **Owners can share their own agents from the Agents page.** "Share…" in a card's ⋮ menu, the sharing status in a card's footer, and the Share button in the builder header open the same dialog. It says that an admin approves each new group and that you'll be notified, that colleagues can chat with the agent and read how it's set up but can't change it, that it answers with your data access limited to what you attached, and warns when the agent is still a draft. For a new group that needs approval the button reads "Send request". You can share only with groups you're in. Fixes TEAG-292.
- **Readable sharing status on agent cards and the Share button:** "Not shared", the group's name, "N groups" or "Everyone", plus "Waiting for approval" or "Declined" next to it when something needs the owner. A pending request for Everyone is marked as waiting in the dialog too.
- **New Requests tab on Content → Agents (`/admin/agents/requests`).** One row per waiting request, oldest first: who would get the agent (group and how many people, or Everyone), the agent with its owner and Ready or Draft, chips for what it opens up, and how long it has waited (flagged after 2 days). Chips show what's attached ("2 knowledge", "3 tools"), risks (Everyone, "All of Dana's data", "All of Dana's connections") and cautions (Draft, Owner deactivated). A summary line ("7 waiting · oldest 3 days · 1 for everyone") and filters (All, Needs a closer look, Everyone, Waiting over 2 days) sit above the list, and the tab shows the number waiting. A row opens a review panel: who asked, how long it has waited, what the group would be able to use, what the agent reaches per area (data, tools, connections, memory: only what's attached, or everything the owner has), the agent's other waiting requests, who can already use it and its history. Decline (with an optional reason) and Approve live in the panel's footer; approving a share with everyone asks for confirmation. After a decision the panel moves to the agent's next waiting request. The admin home card and `#request-<id>` links open the review. `GET /api/admin/agents` rows carry `reach.tables_mode`, `plugins_mode`, `connections_mode` and `memory_mode` (`all` or `selected`).
- **Content → Agents shows "Share pending" on an agent with waiting requests** instead of Approve and Decline on the row; the chip leads to the request on the Requests tab. The "Waiting for approval" filter and `?pending=1` still work.
- **Agent side panel on Content → Agents:** what the agent can reach (attached knowledge and tools by name), its waiting requests with Approve/Decline, who can use it and who granted each group and how, and a history of every request, addition, approval, decline (with its reason), withdrawal and removal (`GET /api/admin/agents/{id}/sharing-history`).
- **In-app notifications for sharing:** the owner is notified when an admin approves or declines (from the request, the Access page, or the admin's own Share dialog). Email and Slack/Telegram still go out when configured.

### Changed

- **A decline reason stays with the owner until they act.** The declined group shows who declined it, when and why, with "Dismiss"; ticking it again asks again. It is no longer cleared just by opening the dialog and no longer expires (`POST /api/sharing/agent/{id}/declines/seen` takes an optional `group_id`).
- The agent builder header ranks its actions. Save is the one primary button, Mark ready shows only while the agent is a draft, and Delete and Revert to draft moved into a "⋮" menu.
- Deleting an agent asks in the app's own confirmation dialog, names the groups that lose access, and says that waiting requests are withdrawn.
- Share dialog toasts and errors say what happened ("Finance can use it now.", "Request sent for Finance. You'll be notified.", "You can only share with groups you're in.") instead of generic or raw API messages.
- The Submissions page and its nav entry now say "agent templates", and the page points to Agents → Requests for share requests. The Agents nav entry says "Every agent people built, and requests to share one".
- The user docs for agents describe sharing from the Agents page and the approval step.

### Fixed

- A request to share an agent no longer waits in a queue no admin can see. Requests used to appear only on the Moderation & Trust page, which is off by default.
- Granting an agent to a group on the Access page (or with `agnes admin grant`) approves that group's waiting request, and the history records it as approved on the Access page. Adding or removing a group from Access or the Share dialog is recorded in the agent's history.
- Unticking a group that is still waiting for approval withdraws the request; deleting an agent withdraws its waiting requests.
- The ⋮ menu on agent cards and in the builder now always appears; it used to be missing when the page script ran before the menu component loaded, leaving no way to delete an agent.
- Saving an agent no longer drops its sharing status from the card and Share button until the page is reloaded.
- `/agents?open=<id>` explains when the agent can't be opened (not shared with you, or deleted) instead of silently showing the list.
- The onboarding tour no longer paints over the Share dialog.
- The admin home's agent-share count is exact and no longer repeats its own title.

### Internal

- Migration `0223_share_requests_owner_seen` (Postgres only) adds `share_requests.owner_seen_at`; `share_requests.note` holds the decision reason. New audit action `agent.share_added`; `share_request.approved|rejected|withdrawn|acknowledged` and `agent.share_removed` are registered.
- The admin-signal filter guard (`tests/test_admin_signals.py`) also accepts a query param read by a React route's `validateSearch`.
